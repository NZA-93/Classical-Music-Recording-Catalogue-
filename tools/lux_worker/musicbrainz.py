"""Rate-limited MusicBrainz + Cover Art Archive client with on-disk caching."""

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


class MusicBrainzClient:
    """Polite <= 1 req/s MusicBrainz WS/2 and Cover Art Archive client."""

    def __init__(
        self,
        cache_dir: pathlib.Path,
        *,
        contact: str = DEFAULT_CONTACT,
        min_interval: float = 1.1,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ):
        self.cache_dir = pathlib.Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.contact = contact or DEFAULT_CONTACT
        self.min_interval = max(1.0, float(min_interval))
        self._sleep = sleep_fn
        self._mono = monotonic_fn
        self._last_net = 0.0
        self.network_calls = 0
        self.cache_hits = 0

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": f"{VERSION} ({self.contact})",
            "Accept": "application/json",
        }

    def _throttle(self) -> None:
        if self._last_net > 0:
            gap = self.min_interval - (self._mono() - self._last_net)
            if gap > 0:
                self._sleep(gap)
        self._last_net = self._mono()

    def _get_json(self, cache_key: str, url: str) -> Optional[dict[str, Any]]:
        digest = hashlib.sha256(cache_key.encode("utf-8")).hexdigest()[:24]
        cpath = self.cache_dir / f"{digest}.json"
        if cpath.exists():
            self.cache_hits += 1
            try:
                return json.loads(cpath.read_text(encoding="utf-8"))
            except Exception:
                pass

        self._throttle()
        self.network_calls += 1
        req = urllib.request.Request(url, headers=self._headers(), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=20.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return None

        cpath.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data

    def search_release_groups(
        self, work_title: str, artist: str = "", *, limit: int = 5
    ) -> list[dict[str, Any]]:
        surname = artist.split(",")[0].strip().split()[-1] if artist else ""
        queries: list[str] = []
        if work_title and surname:
            queries.append(f'releasegroup:"{work_title}" AND artist:{surname}')
            queries.append(f"{work_title} {surname}")
        elif work_title:
            queries.append(work_title)
        elif surname:
            queries.append(f"artist:{surname}")

        for query in queries:
            url = (
                "https://musicbrainz.org/ws/2/release-group?"
                + urllib.parse.urlencode({"query": query, "fmt": "json", "limit": limit})
            )
            data = self._get_json(f"rg_search:{query}:{limit}", url)
            groups = (data or {}).get("release-groups") or []
            if not groups:
                continue
            out = []
            for row in groups:
                mbid = str(row.get("id") or "").lower()
                if not mbid:
                    continue
                artists = ", ".join(
                    ac.get("name") or (ac.get("artist") or {}).get("name") or ""
                    for ac in (row.get("artist-credit") or [])
                    if isinstance(ac, dict)
                ).strip(", ")
                out.append({
                    "mbid": mbid,
                    "title": row.get("title") or "",
                    "primary_type": row.get("primary-type") or "",
                    "secondary_types": list(row.get("secondary-types") or []),
                    "first_release_date": row.get("first-release-date") or "",
                    "artist_credit": artists,
                    "score": row.get("score"),
                })
            if out:
                return out
        return []

    def lookup_releases(self, rg_mbid: str, *, limit: int = 5) -> list[dict[str, Any]]:
        url = (
            "https://musicbrainz.org/ws/2/release?"
            + urllib.parse.urlencode(
                {
                    "release-group": rg_mbid,
                    "inc": "labels+media",
                    "fmt": "json",
                    "limit": limit,
                }
            )
        )
        data = self._get_json(f"rg_releases:{rg_mbid}:{limit}", url)
        if not data:
            return []
        out = []
        for rel in data.get("releases") or []:
            rmbid = str(rel.get("id") or "").lower()
            label_info = rel.get("label-info") or []
            label = ""
            catno = ""
            if label_info and isinstance(label_info[0], dict):
                catno = str(label_info[0].get("catalog-number") or "")
                lbl = label_info[0].get("label") or {}
                if isinstance(lbl, dict):
                    label = str(lbl.get("name") or "")
            media = rel.get("media") or []
            fmt = str(media[0].get("format") or "") if media and isinstance(media[0], dict) else ""
            out.append({
                "mbid": rmbid,
                "title": rel.get("title") or "",
                "date": rel.get("date") or "",
                "country": rel.get("country") or "",
                "barcode": rel.get("barcode") or "",
                "label": label,
                "catno": catno,
                "format": fmt,
            })
        return out

    def has_caa_cover(self, release_mbid: str) -> bool:
        """Check whether Cover Art Archive hosts a front cover for this release MBID."""
        if not release_mbid:
            return False
        cpath = self.cache_dir / f"caa_{release_mbid}.json"
        if cpath.exists():
            self.cache_hits += 1
            try:
                return bool(json.loads(cpath.read_text(encoding="utf-8")).get("ok"))
            except Exception:
                pass

        self._throttle()
        self.network_calls += 1
        url = f"https://coverartarchive.org/release/{release_mbid}/front-250"
        req = urllib.request.Request(url, headers=self._headers(), method="HEAD")
        ok = False
        try:
            with urllib.request.urlopen(req, timeout=12.0) as resp:
                ok = 200 <= resp.status < 400
        except urllib.error.HTTPError as exc:
            ok = False
            exc.close()
        except Exception:
            ok = False
        cpath.write_text(json.dumps({"ok": ok}), encoding="utf-8")
        return ok
