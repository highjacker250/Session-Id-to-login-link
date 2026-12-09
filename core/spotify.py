"""Spotify: session validation, plan/profile details, family invite link."""
from __future__ import annotations

import asyncio
import re
import time
from typing import Any, Optional

import aiohttp

from .models import Bundle, CheckResult

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:132.0) Gecko/20100101 Firefox/132.0"

PROFILE_URL = "https://www.spotify.com/api/account-settings/v1/profile"
FAMILY_URL = "https://www.spotify.com/api/family/v1/family/home"
OVERVIEW_URLS = (
    "https://www.spotify.com/us/account/overview/",
    "https://www.spotify.com/account/overview/",
)

FIELD_ALIASES = {
    "email": ("email", "emailAddress", "accountEmail"),
    "display_name": ("displayName", "name", "username", "profileName"),
    "country": ("country", "countryCode", "countryOfSignup", "market"),
    "plan": ("currentPlan", "plan", "product", "subscriptionPlan", "planName"),
    "premium": ("isPremium", "premium", "isPaid", "isSubscribed"),
}


def _flatten(node: Any, out: dict[str, Any], depth: int = 0) -> None:
    if depth > 8:
        return
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(value, (dict, list)):
                _flatten(value, out, depth + 1)
            elif key not in out:
                out[key] = value
    elif isinstance(node, list):
        for item in node[:20]:
            _flatten(item, out, depth + 1)


def _pick(flat: dict[str, Any], aliases: tuple[str, ...]) -> Any:
    for alias in aliases:
        for key in (alias, alias.lower(), alias.upper()):
            if key in flat and flat[key] not in (None, ""):
                return flat[key]
    # case-insensitive fallback
    lowered = {k.lower(): v for k, v in flat.items()}
    for alias in aliases:
        value = lowered.get(alias.lower())
        if value not in (None, ""):
            return value
    return None


class SpotifyProvider:
    service = "spotify"

    def __init__(self, timeout: int = 25):
        self.timeout = timeout

    def _headers(self, bundle: Bundle, referer: str = "https://www.spotify.com/account/overview/") -> dict[str, str]:
        return {
            "User-Agent": UA,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": referer,
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
            "Cookie": bundle.header(),
        }

    async def check(
        self, session: aiohttp.ClientSession, bundle: Bundle, proxy: Optional[str] = None
    ) -> CheckResult:
        started = time.monotonic()
        result = CheckResult(service=self.service, bundle=bundle)

        sp_dc = bundle.get("sp_dc")
        if not sp_dc:
            result.status = "ERROR"
            result.reason = "no sp_dc cookie"
            return result

        flat: dict[str, Any] = {}
        last_status: Optional[int] = None

        # 1) profile API
        try:
            async with session.get(
                PROFILE_URL,
                headers=self._headers(bundle),
                timeout=aiohttp.ClientTimeout(total=self.timeout),
                allow_redirects=False,
                ssl=False,
                proxy=proxy,
            ) as response:
                last_status = response.status
                if response.status == 200:
                    try:
                        _flatten(await response.json(content_type=None), flat)
                    except Exception:
                        pass
                elif response.status in (401, 403, 302):
                    result.status = "DEAD"
                    result.reason = f"session rejected (http {response.status})"
                    result.http_status = response.status
                    result.latency_ms = int((time.monotonic() - started) * 1000)
                    return result
        except asyncio.TimeoutError:
            result.status = "ERROR"
            result.reason = "timeout"
            result.latency_ms = int((time.monotonic() - started) * 1000)
            return result
        except aiohttp.ClientError as exc:
            result.status = "ERROR"
            result.reason = f"network: {type(exc).__name__}"
            result.latency_ms = int((time.monotonic() - started) * 1000)
            return result

        # 2) family invite (premium family only)
        if _pick(flat, FIELD_ALIASES["premium"]) in (True, "true", "True"):
            try:
                async with session.get(
                    FAMILY_URL,
                    headers=self._headers(bundle, "https://www.spotify.com/account/subscription/"),
                    timeout=aiohttp.ClientTimeout(total=self.timeout),
                    ssl=False,
                    proxy=proxy,
                ) as response:
                    if response.status == 200:
                        try:
                            data = await response.json(content_type=None)
                        except Exception:
                            data = {}
                        token = None
                        if isinstance(data, dict):
                            token = data.get("inviteToken") or data.get("invite_token")
                            if not token:
                                found: dict[str, Any] = {}
                                _flatten(data, found)
                                token = found.get("inviteToken") or found.get("invite_token")
                        if token:
                            result.family_invite = f"https://www.spotify.com/family/join/invite/{token}/"
            except Exception:
                pass

        # 3) overview page fallback when API gave nothing useful
        if not flat:
            for url in OVERVIEW_URLS:
                try:
                    async with session.get(
                        url,
                        headers=self._headers(bundle, referer="https://www.spotify.com/"),
                        timeout=aiohttp.ClientTimeout(total=self.timeout),
                        allow_redirects=True,
                        ssl=False,
                        proxy=proxy,
                    ) as response:
                        last_status = response.status
                        body = await response.text(errors="ignore")
                        final_url = str(response.url)
                except Exception:
                    continue
                if "/login" in final_url or "/signup" in final_url or "accounts.spotify.com" in final_url:
                    result.status = "DEAD"
                    result.reason = "session expired (redirected to login)"
                    result.http_status = last_status
                    result.latency_ms = int((time.monotonic() - started) * 1000)
                    return result

                match = re.search(r'"country"\s*:\s*"([A-Za-z]{2})"', body)
                if match:
                    flat["country"] = match.group(1)
                match = re.search(r'"email"\s*:\s*"([^"]+)"', body)
                if match:
                    flat["email"] = match.group(1)
                if re.search(r"\bPremium\b", body):
                    flat["currentPlan"] = "premium"
                elif re.search(r"\bFree\b", body):
                    flat["currentPlan"] = "free"
                if flat:
                    break

        result.http_status = last_status
        result.latency_ms = int((time.monotonic() - started) * 1000)

        if not flat:
            result.status = "DEAD"
            result.reason = "no account data returned"
            return result

        result.email = _pick(flat, FIELD_ALIASES["email"])
        result.display_name = _pick(flat, FIELD_ALIASES["display_name"])
        country = _pick(flat, FIELD_ALIASES["country"])
        result.country = str(country).upper() if country else None

        premium = _pick(flat, FIELD_ALIASES["premium"])
        plan_raw = _pick(flat, FIELD_ALIASES["plan"])
        plan_text = str(plan_raw or "").lower()

        if premium in (True, "true", "True") or "premium" in plan_text or "duo" in plan_text or "family" in plan_text:
            result.status = "ALIVE"
            result.plan = str(plan_raw).capitalize() if plan_raw else "Premium"
            result.reason = "active subscription"
        elif plan_text:
            result.status = "FREE" if "free" in plan_text else "ALIVE"
            result.plan = str(plan_raw).capitalize()
            result.reason = "free account" if result.status == "FREE" else "active subscription"
        else:
            result.status = "FREE"
            result.reason = "valid session, no plan detected"

        return result
