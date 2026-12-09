"""TV code sign-in — pair a TV with an account using that account's cookie.

The TV shows a short code; whoever is signed in on the web can approve it at
netflix.com/tv8 (newer TVs) or netflix.com/tv2 (older ones). This module posts
that code from a cookie-authenticated session, so one stored account can
authorise the TV without anyone typing a password.

Two paths:
  * browser — drives the real page (Obscura / Playwright). netflix.com/tv8 is a
              client-rendered app, so this is the path that actually works: it
              fills the on-screen field and reads Netflix's own answer back.
  * http    — posts the code to /tv8 and /tv2 directly. Kept as a fallback for
              older receivers / regions where the form is still server-rendered.

Anything the endpoints do not confirm is reported as unconfirmed rather than
counted as a success — a pairing you cannot prove is worth nothing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

import aiohttp

from .models import Bundle

TV8_URL = "https://www.netflix.com/tv8"
TV2_URL = "https://www.netflix.com/tv2"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

CODE_CLEAN = re.compile(r"[^A-Za-z0-9]")

SUCCESS_MARKERS = (
    "you're all set",
    "you’re all set",
    "you are all set",
    "successfully signed in",
    "signed in to your tv",
    "your tv is signed in",
    "continue to netflix",
    "paired successfully",
)

FAILURE_MARKERS = (
    "code is invalid",
    "invalid code",
    "code you entered is incorrect",
    "that code didn",
    "code has expired",
    "try again",
    "we can't find that code",
    "something went wrong",
)

LOGIN_MARKERS = ("/login", "signin")


@dataclass
class TvResult:
    status: str = "UNKNOWN"  # PAIRED | INVALID_CODE | DEAD_SESSION | UNKNOWN | ERROR
    reason: str = ""
    method: str = "http"
    http_status: Optional[int] = None
    final_url: str = ""
    evidence: str = ""
    screenshot: Optional[bytes] = None

    @property
    def ok(self) -> bool:
        return self.status == "PAIRED"

    def line(self) -> str:
        icon = {"PAIRED": "✅", "INVALID_CODE": "❌", "DEAD_SESSION": "🔒"}.get(self.status, "⚠️")
        detail = self.reason or self.status.lower()
        return f"{icon} {detail}"


def normalize_code(raw: str) -> Optional[str]:
    """`abcd-1234` / `ABCD 1234` -> `ABCD1234`."""
    if not raw:
        return None
    code = CODE_CLEAN.sub("", raw).upper()
    if 4 <= len(code) <= 12:
        return code
    return None


def _headers(bundle: Bundle) -> dict[str, str]:
    return {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Cookie": bundle.header(),
        "Upgrade-Insecure-Requests": "1",
        "Origin": "https://www.netflix.com",
        "Referer": TV8_URL,
    }


def _classify(status: int, final_url: str, body: str) -> tuple[str, str]:
    lowered = (body or "").lower()
    if any(marker in final_url.lower() for marker in LOGIN_MARKERS):
        return "DEAD_SESSION", "cookie is not signed in (redirected to login)"
    for marker in SUCCESS_MARKERS:
        if marker in lowered:
            return "PAIRED", "TV approved"
    for marker in FAILURE_MARKERS:
        if marker in lowered:
            snippet = marker
            return "INVALID_CODE", f"Netflix rejected the code ({snippet})"
    if status >= 400:
        return "ERROR", f"http {status}"
    return "UNKNOWN", "no confirmation in the response"


async def pair(
    session: aiohttp.ClientSession,
    bundle: Bundle,
    code: str,
    timeout: int = 25,
    proxy: Optional[str] = None,
) -> TvResult:
    """Approve a TV code over plain HTTP."""
    clean = normalize_code(code)
    if not clean:
        return TvResult(status="INVALID_CODE", reason="code must be 4-12 letters/digits")

    netflix_id = bundle.get("NetflixId")
    if not netflix_id:
        return TvResult(status="DEAD_SESSION", reason="no NetflixId cookie")

    attempts: list[tuple[str, dict[str, str]]] = [
        (TV8_URL, {"code": clean}),
        (TV8_URL, {"code": clean, "flow": "tv8"}),
        (TV2_URL, {"code": clean}),
    ]

    last: TvResult = TvResult(status="UNKNOWN", reason="no attempt ran")
    for url, payload in attempts:
        try:
            async with session.post(
                url,
                data=payload,
                headers=_headers(bundle),
                timeout=aiohttp.ClientTimeout(total=timeout),
                allow_redirects=True,
                ssl=False,
                proxy=proxy,
            ) as response:
                body = await response.text(errors="ignore")
                status = response.status
                final_url = str(response.url)
        except Exception as exc:
            last = TvResult(status="ERROR", reason=f"{type(exc).__name__}", method="http")
            continue

        verdict, reason = _classify(status, final_url, body)
        if verdict == "UNKNOWN" and "match the code on your tv" in (body or "").lower():
            reason = "tv8 is client-rendered — a browser backend is needed to confirm"
        last = TvResult(
            status=verdict,
            reason=reason,
            method="http",
            http_status=status,
            final_url=final_url,
            evidence=(body or "")[:400],
        )

        if verdict == "PAIRED":
            return last
        if verdict == "DEAD_SESSION":
            return last
        if verdict == "INVALID_CODE":
            return last

    return last


async def pair_with_browser(
    browser: Any, bundle: Bundle, code: str
) -> TvResult:
    """Drive the real TV page — most reliable when the form has changed."""
    if browser is None or not getattr(browser, "enabled", False):
        return TvResult(status="ERROR", reason="browser backend disabled", method="browser")
    try:
        data = await browser.submit_tv_code(bundle, code)
    except Exception as exc:
        return TvResult(status="ERROR", reason=f"{type(exc).__name__}", method="browser")

    if data.get("error"):
        return TvResult(status="ERROR", reason=str(data["error"]), method="browser")
    verdict = data.get("status") or "UNKNOWN"
    return TvResult(
        status=verdict,
        reason=data.get("reason") or verdict.lower(),
        method="browser",
        final_url=data.get("url") or "",
        screenshot=data.get("screenshot"),
    )


async def pair_best(
    session: aiohttp.ClientSession,
    bundle: Bundle,
    code: str,
    timeout: int = 25,
    proxy: Optional[str] = None,
    browser: Any = None,
) -> TvResult:
    """Browser first (it can actually see Netflix's answer), HTTP as fallback."""
    if browser is not None and getattr(browser, "enabled", False):
        result = await pair_with_browser(browser, bundle, code)
        if result.status in ("PAIRED", "INVALID_CODE", "DEAD_SESSION"):
            return result
        http_result = await pair(session, bundle, code, timeout=timeout, proxy=proxy)
        if http_result.status in ("PAIRED", "INVALID_CODE", "DEAD_SESSION"):
            if result.reason:
                http_result.reason = f"{http_result.reason} · browser: {result.reason}"
            return http_result
        if result.status == "ERROR" and http_result.status == "ERROR":
            return result
        return http_result if http_result.status != "ERROR" else result

    return await pair(session, bundle, code, timeout=timeout, proxy=proxy)
