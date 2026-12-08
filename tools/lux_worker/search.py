"""Local SearXNG search client and live HTTP 200 URL verifier."""

from __future__ import annotations

import hashlib
import json
import pathlib
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable
from urllib.parse import urlparse

from . import DEFAULT_SEARX_BASE, VERSION

BLOCKED_DOMAINS = frozenset({
    "otto.de",
    "amazon.com",
    "amazon.co.uk",
    "amazon.de",
    "amazon.fr",
    "amazon.it",
    "ebay.com",
    "ebay.co.uk",
    "ebay.de",
    "walmart.com",
    "target.com",
    "temu.com",
    "aliexpress.com",
    "jpc.de",
    "fnac.com",
    "bol.com",
})

PREFERRED_DOMAINS = (
    "gramophone.co.uk",
    "diapasonmag.fr",
    "bbc.co.uk",
    "classicstoday.com",
    "schallplattenkritik.de",
    "loc.gov",
    "musicweb-international.com",
    "bach-cantatas.com",
    "classical-music.com",
    "classica.fr",
    "theguardian.com",
    "discogs.com",
    "musicbrainz.org",
    "prestomusic.com",
    "en.wikipedia.org",
)


def domain_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def is_blocked_url(url: str) -> bool:
    dom = domain_of(url)
    if not dom:
        return True
    if dom.endswith(".wikipedia.org") and dom != "en.wikipedia.org":
        return True
    return any(dom == b or dom.endswith("." + b) for b in BLOCKED_DOMAINS)


def infer_kind(url: str, title: str = "", snippet: str = "") -> str:
    dom = domain_of(url)
    text = f"{title} {snippet}".lower()
    if any(k in text for k in ("grammy", "diapason d'or", "gramophone award", "national recording registry", "schallplattenkritik")):
        return "award"
    if any(k in text for k in ("remaster", "transfer", "sacd", "mastering", "engineering", "dsd", "tape")):
        return "sound"
    if dom in ("discogs.com", "musicbrainz.org", "bach-cantatas.com", "pianistdiscography.com", "prestomusic.com"):
        return "discography"
    if dom in ("loc.gov", "en.wikipedia.org"):
        return "reference"
    return "review"


class SearchVerifier:
    """Queries local SearXNG (:8888) and checks live HTTP reachability of candidate URLs."""

    def __init__(
        self,
        cache_dir: pathlib.Path,
        *,
        searx_base: str = DEFAULT_SEARX_BASE,
        min_interval: float = 1.5,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ):
        self.cache_dir = pathlib.Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.searx_base = (searx_base or DEFAULT_SEARX_BASE).rstrip("/")
        self.min_interval = float(min_interval)
        self._sleep = sleep_fn
        self._mono = monotonic_fn
        self._last_net = 0.0

    def _throttle(self) -> None:
        if self._last_net > 0:
            gap = self.min_interval - (self._mono() - self._last_net)
            if gap > 0:
                self._sleep(gap)
        self._last_net = self._mono()

    def health(self) -> bool:
        try:
            req = urllib.request.Request(f"{self.searx_base}/", method="GET")
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                return resp.status == 200
        except Exception:
            return False

    def search(self, query: str, *, limit: int = 8) -> list[dict[str, Any]]:
        digest = hashlib.sha256(f"sx:{query}:{limit}".encode("utf-8")).hexdigest()[:24]
        cpath = self.cache_dir / f"sx_{digest}.json"
        if cpath.exists():
            try:
                return json.loads(cpath.read_text(encoding="utf-8"))
            except Exception:
                pass

        self._throttle()
        url = (
            f"{self.searx_base}/search?"
            + urllib.parse.urlencode({"q": query, "format": "json"})
        )
        req = urllib.request.Request(
            url, headers={"User-Agent": VERSION, "Accept": "application/json"}, method="GET"
        )
        try:
            with urllib.request.urlopen(req, timeout=18.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception:
            return []

        raw = data.get("results") or []
        cleaned: list[dict[str, Any]] = []
        seen_urls: set[str] = set()
        for row in raw:
            if not isinstance(row, dict):
                continue
            rurl = str(row.get("url") or "").strip()
            if not rurl.lower().startswith(("http://", "https://")):
                continue
            if rurl in seen_urls or is_blocked_url(rurl):
                continue
            seen_urls.add(rurl)
            title = str(row.get("title") or "").strip()
            snippet = str(row.get("content") or "").strip()[:300]
            dom = domain_of(rurl)
            pref_rank = next(
                (idx for idx, pd in enumerate(PREFERRED_DOMAINS) if dom == pd or dom.endswith("." + pd)),
                99,
            )
            cleaned.append({
                "url": rurl,
                "domain": dom,
                "title": title,
                "snippet": snippet,
                "kind": infer_kind(rurl, title, snippet),
                "_rank": pref_rank,
            })
        cleaned.sort(key=lambda r: r["_rank"])
        for r in cleaned:
            r.pop("_rank", None)
        trimmed = cleaned[:limit]
        cpath.write_text(json.dumps(trimmed, ensure_ascii=False), encoding="utf-8")
        return trimmed

    def verify_url(self, url: str, *, timeout: float = 10.0) -> tuple[bool, int, str]:
        """Return (ok, status_code, final_url) after live HTTP check (cached 7 days)."""
        if not url or not url.lower().startswith(("http://", "https://")) or is_blocked_url(url):
            return False, 0, url

        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
        cpath = self.cache_dir / f"url_{digest}.json"
        if cpath.exists():
            try:
                cached = json.loads(cpath.read_text(encoding="utf-8"))
                if time.time() - float(cached.get("ts", 0)) < 7 * 86400:
                    return bool(cached["ok"]), int(cached["status"]), str(cached["final_url"])
            except Exception:
                pass

        headers = {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 ClassicalCatalogueVerifier/2.0",
            "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
        }
        ok = False
        status = 0
        final_url = url
        for method in ("HEAD", "GET"):
            try:
                req = urllib.request.Request(url, headers=headers, method=method)
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    status = int(getattr(resp, "status", 200))
                    final_url = str(resp.geturl() or url)
                    ok = 200 <= status < 400
                    break
            except urllib.error.HTTPError as exc:
                status = int(exc.code)
                exc.close()
                if method == "HEAD" and status in (403, 405, 406, 501):
                    continue
                ok = False
                break
            except Exception:
                ok = False
                status = 0
                if method == "HEAD":
                    continue
                break

        cpath.write_text(
            json.dumps({"ok": ok, "status": status, "final_url": final_url, "ts": time.time()}),
            encoding="utf-8",
        )
        return ok, status, final_url
