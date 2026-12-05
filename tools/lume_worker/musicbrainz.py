"""Polite, disk-cached MusicBrainz WS/2 client (1 req/s, proper User-Agent)."""

from __future__ import annotations

import hashlib
import json
import pathlib
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Optional

from . import DEFAULT_CONTACT, VERSION
from .llm import parse_retry_after

MB_ROOT = "https://musicbrainz.org/ws/2"


class MusicBrainzClient:
    """Rate-limited (1 req/s) and disk-cached MusicBrainz WS/2 client."""

    def __init__(
        self,
        cache_dir: pathlib.Path,
        *,
        contact: str = DEFAULT_CONTACT,
        min_interval: float = 1.05,
        timeout: float = 15.0,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
        opener: Optional[Callable[..., Any]] = None,
    ):
        self.cache_dir = pathlib.Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.user_agent = f"CriticalDiscography-LumeWorker/1.0 ({contact})"
        self.min_interval = min_interval
        self.timeout = timeout
        self._sleep = sleep_fn
        self._monotonic = monotonic_fn
        self._opener = opener or urllib.request.urlopen
        self._last_call: Optional[float] = None
        self.network_calls = 0
        self.cache_hits = 0

    def _cache_path(self, key: str) -> pathlib.Path:
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.json"

    def _throttle(self) -> None:
        if self._last_call is not None and self.min_interval > 0:
            elapsed = self._monotonic() - self._last_call
            wait = self.min_interval - elapsed
            if wait > 0:
                self._sleep(wait)
        self._last_call = self._monotonic()

    def _get_json(self, url: str) -> Optional[dict[str, Any]]:
        cpath = self._cache_path(url)
        if cpath.exists():
            self.cache_hits += 1
            with open(cpath, encoding="utf-8") as fh:
                cached = json.load(fh)
            return cached.get("data")

        self._throttle()
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": self.user_agent,
                "Accept": "application/json",
            },
        )
        self.network_calls += 1
        try:
            with self._opener(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
                data = json.loads(raw)
        except urllib.error.HTTPError as exc:
            try:
                if exc.code == 404:
                    self._write_cache(cpath, url, None)
                    return None
                if exc.code in (429, 503):
                    retry = parse_retry_after(
                        exc.headers.get("Retry-After") if exc.headers else None
                    )
                    self._sleep(min(retry if retry is not None else 2.0, 10.0))
                    return None
                return None
            finally:
                exc.close()
        except Exception:
            return None

        self._write_cache(cpath, url, data)
        return data

    def _write_cache(self, path: pathlib.Path, url: str, data: Any) -> None:
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"url": url, "data": data}, fh, ensure_ascii=False)
        tmp.replace(path)

    def search_release_groups(
        self,
        work_title: str,
        artist: str = "",
        *,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        """Search release-groups by work title and primary artist."""
        if not work_title:
            return []
        terms = f'{work_title} AND artist:"{artist}"' if artist else work_title
        q = urllib.parse.urlencode({"query": terms, "fmt": "json", "limit": limit})
        data = self._get_json(f"{MB_ROOT}/release-group/?{q}")
        if not isinstance(data, dict):
            return []
        groups = data.get("release-groups") or []
        return [self._summarize_rg(g) for g in groups if isinstance(g, dict) and g.get("id")]

    def lookup_release_group(self, mbid: str) -> Optional[dict[str, Any]]:
        """Lookup a release-group by MBID including artist credits and releases."""
        if not mbid:
            return None
        q = urllib.parse.urlencode({"fmt": "json", "inc": "artist-credits+releases"})
        data = self._get_json(f"{MB_ROOT}/release-group/{mbid}?{q}")
        if not isinstance(data, dict) or not data.get("id"):
            return None
        return self._summarize_rg(data)

    def lookup_releases(self, rg_mbid: str, *, limit: int = 10) -> list[dict[str, Any]]:
        """Lookup physical releases under a release-group for label/catno evidence."""
        if not rg_mbid:
            return []
        q = urllib.parse.urlencode(
            {
                "release-group": rg_mbid,
                "fmt": "json",
                "inc": "labels",
                "limit": limit,
            }
        )
        data = self._get_json(f"{MB_ROOT}/release?{q}")
        if not isinstance(data, dict):
            return []
        out: list[dict[str, Any]] = []
        for rel in data.get("releases") or []:
            if not isinstance(rel, dict):
                continue
            label_info = rel.get("label-info") or []
            labels = []
            for li in label_info:
                if not isinstance(li, dict):
                    continue
                lbl = (li.get("label") or {}).get("name")
                catno = li.get("catalog-number")
                if lbl or catno:
                    labels.append({"label": lbl, "catno": catno})
            out.append(
                {
                    "release_mbid": rel.get("id"),
                    "title": rel.get("title"),
                    "date": rel.get("date"),
                    "country": rel.get("country"),
                    "barcode": rel.get("barcode"),
                    "labels": labels,
                }
            )
        return out

    @staticmethod
    def _summarize_rg(group: dict[str, Any]) -> dict[str, Any]:
        credits = []
        for ac in group.get("artist-credit") or []:
            if isinstance(ac, dict):
                name = ac.get("name") or (ac.get("artist") or {}).get("name")
                if name:
                    credits.append(name)
        return {
            "mbid": group.get("id"),
            "title": group.get("title") or "",
            "first_release_date": group.get("first-release-date") or "",
            "primary_type": group.get("primary-type") or "",
            "secondary_types": list(group.get("secondary-types") or []),
            "disambiguation": group.get("disambiguation") or "",
            "mb_search_score": group.get("score"),
            "artists": credits,
        }
