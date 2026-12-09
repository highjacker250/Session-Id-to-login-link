"""Batch orchestration: concurrency, proxy rotation, retries, verification."""
from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable, Optional

import aiohttp

from .browser import BrowserVerifier
from .models import Bundle, CheckResult
from .netflix import NetflixProvider
from .proxies import SOCKS_SCHEMES, ProxyPool, scheme_of
from .spotify import SpotifyProvider

try:  # optional
    from aiohttp_socks import ProxyConnector
except Exception:  # pragma: no cover
    ProxyConnector = None

ProgressCB = Optional[Callable[[int, int], Awaitable[None]]]

PROVIDERS = {
    "netflix": NetflixProvider,
    "spotify": SpotifyProvider,
}


def parse_proxy_line(line: str) -> Optional[str]:
    from .proxies import normalize

    return normalize(line)


class Checker:
    def __init__(
        self,
        concurrency: int = 20,
        timeout: int = 25,
        proxies: Optional[list[str]] = None,
        generate_nftoken: bool = True,
        nftoken_for_free: bool = False,
        browser: Optional[BrowserVerifier] = None,
        browser_verify: str = "off",
        skip_local_expired: bool = True,
        trust_env: bool = True,
        proxy_pool: Optional[ProxyPool] = None,
    ):
        self.concurrency = max(1, min(concurrency, 100))
        self.timeout = timeout
        self.proxies = proxies or []
        self.generate_nftoken = generate_nftoken
        self.nftoken_for_free = nftoken_for_free
        self.browser = browser
        self.browser_verify = (browser_verify or "off").lower()
        self.skip_local_expired = skip_local_expired
        self.trust_env = trust_env
        self.pool = proxy_pool
        self._socks_sessions: dict[str, aiohttp.ClientSession] = {}
        self.proxy_hits = 0
        self.direct_hits = 0

    # ------------------------------------------------------------------ #
    def _build_provider(self, service: str):
        if service == "netflix":
            return NetflixProvider(
                timeout=self.timeout,
                generate_nftoken=self.generate_nftoken,
                nftoken_for_free=self.nftoken_for_free,
            )
        if service == "spotify":
            return SpotifyProvider(timeout=self.timeout)
        return None

    def _next_proxy(self, slot: int, attempt: int) -> Optional[str]:
        if self.pool is not None and self.pool.enabled:
            picked = self.pool.pick()
            if picked:
                return picked
        if self.proxies:
            return self.proxies[(slot + attempt) % len(self.proxies)]
        return None

    def _socks_session(self, proxy: str) -> Optional[aiohttp.ClientSession]:
        """A socks proxy needs its own connector, so cache one per proxy."""
        if ProxyConnector is None:
            return None
        session = self._socks_sessions.get(proxy)
        if session is None or session.closed:
            try:
                session = aiohttp.ClientSession(
                    connector=ProxyConnector.from_url(proxy, rdns=True),
                    timeout=aiohttp.ClientTimeout(total=self.timeout + 10),
                    trust_env=False,
                )
            except Exception:
                return None
            self._socks_sessions[proxy] = session
        return session

    async def _check_one(
        self,
        session: aiohttp.ClientSession,
        bundle: Bundle,
        semaphore: asyncio.Semaphore,
        proxy_slot: int = 0,
    ) -> CheckResult:
        service = bundle.service()
        result = CheckResult(service=service, bundle=bundle)

        if service == "unknown":
            result.status = "ERROR"
            result.reason = "unrecognized cookie set"
            return result

        if self.skip_local_expired and bundle.is_expired():
            result.status = "DEAD"
            result.reason = "expired (local timestamp)"
            return result

        provider = self._build_provider(service)

        for attempt in range(2):
            proxy = self._next_proxy(proxy_slot, attempt)
            use_session = session
            use_proxy = proxy
            if proxy and scheme_of(proxy) in SOCKS_SCHEMES:
                socks = self._socks_session(proxy)
                if socks is None:
                    use_session, use_proxy = session, None
                else:
                    use_session, use_proxy = socks, None

            started = time.monotonic()
            try:
                result = await provider.check(use_session, bundle, proxy=use_proxy)
            except Exception as exc:
                result = CheckResult(
                    service=service,
                    status="ERROR",
                    reason=f"{type(exc).__name__}",
                    bundle=bundle,
                )
            finally:
                latency = int((time.monotonic() - started) * 1000)
                if self.pool is not None:
                    self.pool.release(proxy)

            if proxy:
                self.proxy_hits += 1
                ok = result.status != "ERROR"
                if self.pool is not None:
                    self.pool.report(proxy, ok, result.latency_ms or latency)
                elif not ok:
                    # rotate a bad static proxy to the back of the line
                    try:
                        self.proxies.remove(proxy)
                        self.proxies.append(proxy)
                    except ValueError:
                        pass
            else:
                self.direct_hits += 1

            if result.status != "ERROR":
                break
            await asyncio.sleep(0.4 * (attempt + 1))

        if self.browser and self.browser.enabled and self.browser_verify != "off":
            needs = self.browser_verify == "all" or (
                self.browser_verify == "alive" and result.status == "ALIVE"
            )
            if needs:
                try:
                    verification = await self.browser.verify(bundle, service)
                except Exception as exc:
                    verification = {"error": f"{type(exc).__name__}"}
                if verification.get("error"):
                    result.browser_verified = f"error: {verification['error']}"
                else:
                    result.browser_verified = "logged in" if verification.get("logged_in") else "not logged in"
                    result.screenshot = verification.get("screenshot")
                    if verification.get("email") and not result.email:
                        result.email = verification["email"]
                    if verification.get("country") and not result.country:
                        result.country = verification["country"]

        return result

    # ------------------------------------------------------------------ #
    async def run(self, bundles: list[Bundle], progress: ProgressCB = None) -> list[CheckResult]:
        if not bundles:
            return []

        if self.pool is not None and self.pool.enabled and not self.pool.alive_count():
            # first run with an empty pool: stock it once so the batch uses proxies
            try:
                await self.pool.ensure(force=not self.pool.stats()["candidates"])
            except Exception:
                pass

        semaphore = asyncio.Semaphore(self.concurrency)
        results: list[Optional[CheckResult]] = [None] * len(bundles)
        done = 0
        total = len(bundles)
        lock = asyncio.Lock()

        connector = aiohttp.TCPConnector(limit=self.concurrency * 2, ssl=False, ttl_dns_cache=300)
        timeout = aiohttp.ClientTimeout(total=self.timeout + 10, connect=15)

        async def worker(index: int, bundle: Bundle) -> None:
            nonlocal done
            async with semaphore:
                result = await self._check_one(session, bundle, semaphore, proxy_slot=index)
                results[index] = result
            async with lock:
                done += 1
                if progress and (done % 5 == 0 or done == total):
                    await progress(done, total)

        async with aiohttp.ClientSession(
            connector=connector, timeout=timeout, trust_env=self.trust_env
        ) as session:
            await asyncio.gather(*(worker(i, b) for i, b in enumerate(bundles)))

        await self.close()
        return [r for r in results if r is not None]

    async def close(self) -> None:
        for session in self._socks_sessions.values():
            try:
                await session.close()
            except Exception:
                pass
        self._socks_sessions.clear()


async def quick_check(
    bundle: Bundle,
    timeout: int = 25,
    generate_nftoken: bool = True,
    proxy: Optional[str] = None,
    trust_env: bool = True,
    proxy_pool: Optional[ProxyPool] = None,
) -> CheckResult:
    """Single-account convenience wrapper."""
    checker = Checker(
        concurrency=1,
        timeout=timeout,
        proxies=[proxy] if proxy else [],
        generate_nftoken=generate_nftoken,
        trust_env=trust_env,
        proxy_pool=proxy_pool,
    )
    results = await checker.run([bundle])
    return results[0]


def summarize(results: list[CheckResult]) -> dict[str, int]:
    return {
        "total": len(results),
        "alive": sum(1 for r in results if r.status == "ALIVE"),
        "free": sum(1 for r in results if r.status == "FREE"),
        "dead": sum(1 for r in results if r.status == "DEAD"),
        "error": sum(1 for r in results if r.status == "ERROR"),
        "nftoken": sum(1 for r in results if r.nftoken),
        "elapsed": int(time.time()),
    }
