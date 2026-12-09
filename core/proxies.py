"""Free rotating proxy pool.

Pulls public lists, health-checks them in the background, then hands a fresh
working proxy to every check. Nothing here is guaranteed forever — free proxies
die constantly — so the pool keeps re-fetching and re-validating on a timer and
simply falls back to a direct connection when it has nothing usable.

Sources (all public, plain-text):
  * proxifly/free-proxy-list   — mixed schemes, one `scheme://host:port` per line
  * TheSpeedX/PROXY-List       — host:port files split by protocol
  * ProxyScrape / proxy-list.download — extra http lists

Not list sources, wired differently:
  * oxylabs/free-proxy-list    — a sign-up product, not a scrapeable list, so it
                                 is supported as *your own* credentials instead
                                 (OXYLABS_* in .env -> static proxy)
  * snail007/goproxy           — a proxy *server*, not a list. Point GOPROXY_URL
                                 at your own instance and it is used as a proxy.

Only http(s) proxies rotate per request. socks4/socks5 are collected too and
used when `aiohttp-socks` is installed, through a dedicated connector.
"""
from __future__ import annotations

import asyncio
import os
import random
import re
import time
from dataclasses import dataclass, field
from typing import Iterable, Optional

import aiohttp

try:  # optional — only needed for socks proxies
    from aiohttp_socks import ProxyConnector
except Exception:  # pragma: no cover
    ProxyConnector = None


async def _curl(url: str, timeout: int = 25) -> str:
    """Last-resort fetch through the system curl (works where aiohttp DNS fails)."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "curl", "-sL", "--max-time", str(timeout), "-A",
            "Mozilla/5.0 (compatible; cookie-bot/1.0)", url,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await proc.communicate()
        return out.decode("utf-8", errors="ignore") if out else ""
    except Exception:
        return ""


HTTP_SCHEMES = {"http", "https"}
SOCKS_SCHEMES = {"socks4", "socks4a", "socks5", "socks5h"}

_ADDR = re.compile(
    r"^(?:(?P<scheme>[a-zA-Z0-9]+)://)?"
    r"(?:(?P<user>[^:@/\s]+):(?P<password>[^@/\s]+)@)?"
    r"(?P<host>(?:\d{1,3}\.){3}\d{1,3}):(?P<port>\d{1,5})/?$"
)


@dataclass(frozen=True)
class Source:
    name: str
    url: str
    scheme: str = "http"


DEFAULT_SOURCES: tuple[Source, ...] = (
    Source(
        "proxifly",
        "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/all/data.txt",
        "",
    ),
    Source(
        "speedx-http",
        "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt",
        "http",
    ),
    Source(
        "proxyscrape",
        "https://api.proxyscrape.com/v2/?request=displayproxies&protocol=http"
        "&timeout=10000&country=all&ssl=all&anonymity=all",
        "http",
    ),
    Source(
        "proxy-list-download",
        "https://www.proxy-list.download/api/v1/get?type=http",
        "http",
    ),
    Source(
        "speedx-socks5",
        "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/socks5.txt",
        "socks5",
    ),
)


def normalize(line: str, default_scheme: str = "http") -> Optional[str]:
    """`1.2.3.4:8080`, `http://1.2.3.4:8080`, `user:pass@1.2.3.4:8080` -> url."""
    raw = (line or "").strip().strip('",')
    if not raw or raw.startswith("#") or raw.startswith("//"):
        return None
    match = _ADDR.match(raw)
    if not match:
        return None
    scheme = (match.group("scheme") or default_scheme or "http").lower()
    if scheme in ("https", "ssl"):
        scheme = "http"
    if scheme not in HTTP_SCHEMES and scheme not in SOCKS_SCHEMES:
        return None
    user = match.group("user")
    password = match.group("password")
    auth = f"{user}:{password}@" if user and password else ""
    port = int(match.group("port"))
    if not 0 < port < 65536:
        return None
    return f"{scheme}://{auth}{match.group('host')}:{port}"


def scheme_of(url: str) -> str:
    return url.split("://", 1)[0].lower() if "://" in url else "http"


@dataclass
class ProxyEntry:
    url: str
    source: str = "manual"
    ok_count: int = 0
    fail_count: int = 0
    fail_streak: int = 0
    last_ok: float = 0.0
    last_check: float = 0.0
    latency_ms: int = 0
    in_flight: int = 0
    unsupported: bool = False

    @property
    def scheme(self) -> str:
        return scheme_of(self.url)

    def healthy(self, now: float, ttl: float) -> bool:
        return (
            not self.unsupported
            and self.last_ok > 0
            and (now - self.last_ok) <= ttl
            and self.fail_streak < 3
        )

    def cooling(self, now: float, cooldown: float) -> bool:
        return self.fail_streak >= 3 and (now - self.last_check) < cooldown


class ProxyPool:
    """Round-robin pool with background refresh + health tracking."""

    def __init__(
        self,
        enabled: bool = True,
        sources: Iterable[Source] = DEFAULT_SOURCES,
        static: Iterable[str] = (),
        timeout: float = 7.0,
        check_url: str = "https://api.ipify.org?format=json",
        max_candidates: int = 1200,
        max_validate: int = 240,
        workers: int = 60,
        health_ttl: float = 1500.0,
        cooldown: float = 600.0,
        refresh_interval: float = 1800.0,
        allow_socks: bool = True,
    ):
        self.enabled = enabled
        self.sources = tuple(sources)
        self.static = tuple(static)
        self.timeout = timeout
        self.check_url = check_url
        self.max_candidates = max(1, max_candidates)
        self.max_validate = max(1, max_validate)
        self.workers = max(1, min(workers, 200))
        self.health_ttl = health_ttl
        self.cooldown = cooldown
        self.refresh_interval = refresh_interval
        self.allow_socks = allow_socks and ProxyConnector is not None

        self._entries: dict[str, ProxyEntry] = {}
        self._cursor = 0
        self._lock = asyncio.Lock()
        self._last_fetch = 0.0
        self._last_validate = 0.0
        self._fetching = False
        self._validating = False
        self._task: Optional[asyncio.Task] = None
        self.last_error = ""
        self.requests = 0
        self.failures = 0

        for url in self.static:
            norm = normalize(url) if "://" not in url else url.strip()
            if norm:
                # not trusted until it passes a probe — a stale entry must not
                # look healthy just because someone put it in the env
                self._entries[norm] = ProxyEntry(url=norm, source="static")

    # ------------------------------------------------------------------ #
    # fetching
    # ------------------------------------------------------------------ #
    async def _fetch_source(self, session: aiohttp.ClientSession, source: Source) -> list[str]:
        text = ""
        try:
            async with session.get(
                source.url,
                timeout=aiohttp.ClientTimeout(total=25),
                headers={"User-Agent": "Mozilla/5.0 (compatible; cookie-bot/1.0)"},
            ) as response:
                if response.status == 200:
                    text = await response.text(errors="ignore")
        except Exception:
            text = ""
        if not text:
            # some hosts only resolve through the system resolver — curl still works
            text = await _curl(source.url)
        if not text:
            return []

        found: list[str] = []
        for line in text.splitlines():
            url = normalize(line, source.scheme or "http")
            if url:
                found.append(url)
        return found

    async def fetch(self) -> int:
        """Pull every source, merge new proxies into the pool."""
        if not self.enabled or self._fetching:
            return 0
        self._fetching = True
        added = 0
        try:
            connector = aiohttp.TCPConnector(ssl=False, limit=8)
            async with aiohttp.ClientSession(connector=connector) as session:
                results = await asyncio.gather(
                    *(self._fetch_source(session, s) for s in self.sources),
                    return_exceptions=True,
                )
            per_source = max(20, self.max_candidates // max(1, len(self.sources)))
            async with self._lock:
                for source, batch in zip(self.sources, results):
                    if not isinstance(batch, list):
                        continue
                    for url in batch[:per_source]:
                        if url in self._entries:
                            continue
                        scheme = scheme_of(url)
                        entry = ProxyEntry(url=url, source=source.name)
                        if scheme in SOCKS_SCHEMES and not self.allow_socks:
                            entry.unsupported = True
                        self._entries[url] = entry
                        added += 1
                        if len(self._entries) >= self.max_candidates:
                            break
                    if len(self._entries) >= self.max_candidates:
                        break
            self._last_fetch = time.time()
        finally:
            self._fetching = False
        return added

    # ------------------------------------------------------------------ #
    # validation
    # ------------------------------------------------------------------ #
    async def _probe(self, url: str) -> tuple[bool, int]:
        started = time.monotonic()
        scheme = scheme_of(url)
        try:
            if scheme in SOCKS_SCHEMES and ProxyConnector is not None:
                connector = ProxyConnector.from_url(url, rdns=True)
                async with aiohttp.ClientSession(
                    connector=connector, timeout=aiohttp.ClientTimeout(total=self.timeout)
                ) as session:
                    async with session.get(self.check_url) as response:
                        await response.read()
                        return response.status < 400, int((time.monotonic() - started) * 1000)
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.timeout)
            ) as session:
                async with session.get(self.check_url, proxy=url, ssl=False) as response:
                    await response.read()
                    return response.status < 400, int((time.monotonic() - started) * 1000)
        except Exception:
            return False, int((time.monotonic() - started) * 1000)

    def _candidates(self, limit: int) -> list[ProxyEntry]:
        now = time.time()
        pool = [
            entry
            for entry in self._entries.values()
            if not entry.unsupported and not entry.cooling(now, self.cooldown)
        ]
        # never validated first, then stalest
        pool.sort(key=lambda e: (e.last_ok > 0, e.last_check))
        return pool[:limit]

    async def validate(self, limit: Optional[int] = None) -> int:
        """Probe up to `limit` candidates and mark the working ones alive."""
        if not self.enabled or self._validating:
            return 0
        self._validating = True
        alive = 0
        semaphore = asyncio.Semaphore(self.workers)
        batch = self._candidates(limit or self.max_validate)

        async def worker(entry: ProxyEntry) -> None:
            nonlocal alive
            async with semaphore:
                ok, latency = await self._probe(entry.url)
                now = time.time()
                entry.last_check = now
                entry.latency_ms = latency
                if ok:
                    entry.ok_count += 1
                    entry.fail_streak = 0
                    entry.last_ok = now
                    alive += 1
                else:
                    entry.fail_count += 1
                    entry.fail_streak += 1

        try:
            await asyncio.gather(*(worker(entry) for entry in batch))
            self._last_validate = time.time()
        finally:
            self._validating = False
        return alive

    async def refresh(self, validate: bool = True, limit: Optional[int] = None) -> dict:
        added = await self.fetch()
        alive = await self.validate(limit) if validate else 0
        return {"added": added, "alive": alive, "total": len(self._entries)}

    async def ensure(self, force: bool = False) -> None:
        """Cheap gate: refresh only when the pool looks stale/empty."""
        if not self.enabled:
            return
        now = time.time()
        stale = (now - self._last_fetch) > self.refresh_interval
        empty = not self.alive_count()
        if force or (stale and not self._fetching):
            await self.refresh(validate=True)
        elif empty and (now - self._last_validate) > 60 and not self._validating:
            await self.validate()

    # ------------------------------------------------------------------ #
    # rotation
    # ------------------------------------------------------------------ #
    def alive_count(self) -> int:
        now = time.time()
        return sum(1 for e in self._entries.values() if e.healthy(now, self.health_ttl))

    def pick(self) -> Optional[str]:
        """Next healthy proxy, round-robin. None => go direct."""
        if not self.enabled:
            return None
        now = time.time()
        healthy = [e for e in self._entries.values() if e.healthy(now, self.health_ttl)]
        if not healthy:
            return None
        # prefer the least busy proxy so parallel workers spread out
        healthy.sort(key=lambda e: (e.in_flight, e.latency_ms or 9999))
        window = healthy[: max(4, len(healthy) // 4)]
        entry = window[self._cursor % len(window)]
        self._cursor += 1
        entry.in_flight += 1
        self.requests += 1
        return entry.url

    def release(self, url: Optional[str]) -> None:
        if not url:
            return
        entry = self._entries.get(url)
        if entry and entry.in_flight:
            entry.in_flight -= 1

    def report(self, url: Optional[str], ok: bool, latency_ms: int = 0) -> None:
        if not url:
            return
        entry = self._entries.get(url)
        if not entry:
            return
        now = time.time()
        entry.last_check = now
        if latency_ms:
            entry.latency_ms = latency_ms
        if ok:
            entry.ok_count += 1
            entry.fail_streak = 0
            entry.last_ok = now
        else:
            self.failures += 1
            entry.fail_count += 1
            entry.fail_streak += 1

    # ------------------------------------------------------------------ #
    def stats(self) -> dict:
        now = time.time()
        alive = self.alive_count()
        by_scheme: dict[str, int] = {}
        for entry in self._entries.values():
            if entry.healthy(now, self.health_ttl):
                by_scheme[entry.scheme] = by_scheme.get(entry.scheme, 0) + 1
        by_source: dict[str, int] = {}
        for entry in self._entries.values():
            by_source[entry.source] = by_source.get(entry.source, 0) + 1
        return {
            "enabled": self.enabled,
            "candidates": len(self._entries),
            "alive": alive,
            "by_scheme": by_scheme,
            "by_source": by_source,
            "requests": self.requests,
            "failures": self.failures,
            "last_fetch": int(self._last_fetch or 0),
            "last_validate": int(self._last_validate or 0),
            "ready": alive > 0,
        }

    # ------------------------------------------------------------------ #
    async def run_forever(self) -> None:
        """Background loop: refresh on start, then keep the pool warm."""
        if not self.enabled:
            return
        try:
            await self.refresh(validate=True)
        except Exception:
            pass
        while True:
            try:
                await asyncio.sleep(max(120, self.refresh_interval))
                await self.refresh(validate=True)
            except asyncio.CancelledError:
                return
            except Exception:
                await asyncio.sleep(60)

    def start(self) -> asyncio.Task:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self.run_forever())
        return self._task

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except Exception:
                pass
            self._task = None


# --------------------------------------------------------------------------- #
# construction from env
# --------------------------------------------------------------------------- #
def providers_from_env() -> list[Source]:
    raw = os.getenv("PROXY_SOURCES", "").strip()
    if not raw:
        return list(DEFAULT_SOURCES)
    named = {s.name: s for s in DEFAULT_SOURCES}
    out: list[Source] = []
    for piece in raw.split(","):
        key = piece.strip()
        if not key:
            continue
        if key in named:
            out.append(named[key])
        elif key.startswith("http"):
            out.append(Source(f"custom-{len(out)}", key, "http"))
    return out or list(DEFAULT_SOURCES)


def static_from_env() -> list[str]:
    out: list[str] = []

    # your own proxies, one per line / comma separated
    for piece in re.split(r"[\s,]+", os.getenv("CUSTOM_PROXIES", "").strip()):
        url = normalize(piece) if piece else None
        if url:
            out.append(url)

    # a proxy you run yourself (goproxy / any other) — used as a single proxy
    goproxy = os.getenv("GOPROXY_URL", "").strip()
    if goproxy:
        out.append(goproxy)

    # Oxylabs (or any) account-based proxy: host + port + user + pass
    host = os.getenv("OXYLABS_HOST", "").strip()
    port = os.getenv("OXYLABS_PORT", "").strip()
    user = os.getenv("OXYLABS_USER", "").strip()
    password = os.getenv("OXYLABS_PASS", "").strip()
    if host and port:
        auth = f"{user}:{password}@" if user and password else ""
        out.append(f"http://{auth}{host}:{port}")

    return list(dict.fromkeys(out))


def pool_from_env(static_only: bool = False) -> ProxyPool:
    mode = os.getenv("PROXY_MODE", "rotate").strip().lower()
    enabled = mode in ("rotate", "on", "yes", "true", "1", "single", "static")
    static = static_from_env()
    pool = ProxyPool(
        enabled=enabled,
        sources=[] if (static_only or mode in ("single", "static")) else providers_from_env(),
        static=static,
        timeout=float(os.getenv("PROXY_TIMEOUT", "7")),
        check_url=os.getenv("PROXY_CHECK_URL", "https://api.ipify.org?format=json").strip(),
        max_candidates=int(os.getenv("PROXY_MAX", "1200")),
        max_validate=int(os.getenv("PROXY_VALIDATE", "240")),
        workers=int(os.getenv("PROXY_WORKERS", "60")),
        health_ttl=float(os.getenv("PROXY_TTL", "1500")),
        refresh_interval=float(os.getenv("PROXY_REFRESH", "1800")),
        allow_socks=os.getenv("PROXY_SOCKS", "yes").lower() in ("1", "yes", "true", "on"),
    )
    return pool
