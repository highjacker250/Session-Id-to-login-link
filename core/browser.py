"""Headless-browser verification layer.

Two backends:
  * obscura    -> attach to a running Obscura instance over CDP (antidetect, Rust)
  * playwright -> launch a local Chromium

Both go through the same Playwright API, so the calling code is identical.
"""
from __future__ import annotations

import asyncio
import os
import shutil
from typing import Any, Optional

from .models import Bundle

DEFAULT_DOMAINS = {
    "netflix": ".netflix.com",
    "spotify": ".spotify.com",
}

TARGETS = {
    "netflix": "https://www.netflix.com/browse",
    "spotify": "https://open.spotify.com/",
}

LOGGED_OUT_HINTS = {
    "netflix": ("/login",),
    "spotify": ("/login", "/signup", "accounts.spotify.com"),
}


def _pw_cookies(bundle: Bundle, service: str) -> list[dict[str, Any]]:
    default_domain = DEFAULT_DOMAINS.get(service, "")
    out: list[dict[str, Any]] = []
    for cookie in bundle.cookies:
        domain = cookie.domain or default_domain
        if domain.startswith("#HttpOnly_"):
            domain = domain[len("#HttpOnly_") :]
        if not domain:
            continue
        item: dict[str, Any] = {
            "name": cookie.name,
            "value": cookie.value,
            "domain": domain,
            "path": cookie.path or "/",
            "secure": bool(cookie.secure),
            "httpOnly": bool(cookie.http_only),
        }
        if cookie.expires:
            item["expires"] = float(cookie.expires)
        out.append(item)
    return out


class BrowserVerifier:
    def __init__(
        self,
        mode: str = "none",
        cdp_url: str = "http://127.0.0.1:9222",
        timeout_ms: int = 45_000,
        screenshots: bool = True,
    ):
        self.mode = (mode or "none").lower()
        self.cdp_url = cdp_url
        self.timeout_ms = timeout_ms
        self.screenshots = screenshots
        self._playwright = None
        self._browser = None

    @property
    def enabled(self) -> bool:
        return self.mode in ("obscura", "playwright", "chromium")

    async def start(self) -> None:
        if not self.enabled or self._browser is not None:
            return
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                "playwright is not installed. Run: pip install playwright && playwright install chromium"
            ) from exc

        self._playwright = await async_playwright().start()

        if self.mode == "obscura":
            self._browser = await self._playwright.chromium.connect_over_cdp(self.cdp_url)
        else:
            launch: dict[str, Any] = {
                "headless": True,
                "args": ["--no-sandbox", "--disable-dev-shm-usage"],
            }
            # use a system chromium when playwright's own build is not installed
            exe = os.getenv("CHROMIUM_PATH", "").strip() or next(
                (p for p in (shutil.which("chromium"), shutil.which("google-chrome"),
                             shutil.which("chromium-browser")) if p),
                None,
            )
            if exe:
                launch["executable_path"] = exe
            self._browser = await self._playwright.chromium.launch(**launch)

    async def close(self) -> None:
        try:
            if self._browser is not None:
                await self._browser.close()
        except Exception:
            pass
        self._browser = None
        try:
            if self._playwright is not None:
                await self._playwright.stop()
        except Exception:
            pass
        self._playwright = None

    async def submit_tv_code(self, bundle: Bundle, code: str) -> dict[str, Any]:
        """Enter a TV code on netflix.com/tv8 with this account's cookies."""
        from .tvlogin import TV8_URL, _classify, normalize_code

        result: dict[str, Any] = {
            "status": "UNKNOWN",
            "reason": "",
            "url": None,
            "title": None,
            "screenshot": None,
            "error": None,
        }
        clean = normalize_code(code)
        if not clean:
            result["status"] = "INVALID_CODE"
            result["reason"] = "code must be 4-12 letters/digits"
            return result
        if not self.enabled:
            result["error"] = "browser backend disabled"
            return result

        await self.start()
        context = None
        try:
            context = await self._browser.new_context(
                viewport={"width": 1280, "height": 800}, locale="en-US"
            )
            cookies = _pw_cookies(bundle, "netflix")
            if cookies:
                await context.add_cookies(cookies)

            page = await context.new_page()
            page.set_default_timeout(self.timeout_ms)
            await page.goto(TV8_URL, wait_until="domcontentloaded")
            await asyncio.sleep(2.0)

            if "/login" in (page.url or "").lower():
                result["status"] = "DEAD_SESSION"
                result["reason"] = "cookie is not signed in (redirected to login)"
                result["url"] = page.url
                return result

            selector = None
            for candidate in (
                'input[name="code"]',
                "input#code",
                'input[placeholder*="code" i]',
                'input[type="text"]',
                'input[inputmode="numeric"]',
            ):
                try:
                    if await page.locator(candidate).count():
                        selector = candidate
                        break
                except Exception:
                    continue

            if selector is None:
                result["error"] = "no code field on the page"
                result["url"] = page.url
                return result

            await page.fill(selector, clean)
            # the TV field is numeric on most receivers — if it stripped letters,
            # fall back to the digits the user actually read off the screen
            try:
                typed = await page.input_value(selector)
                digits = "".join(ch for ch in clean if ch.isdigit())
                if typed and len(typed) < len(clean) and len(digits) >= 4:
                    await page.fill(selector, digits)
            except Exception:
                pass
            submitted = False
            for candidate in (
                'button[type="submit"]',
                'button:has-text("Continue")',
                'button:has-text("Sign in")',
                'input[type="submit"]',
            ):
                try:
                    if await page.locator(candidate).count():
                        await page.locator(candidate).first.click()
                        submitted = True
                        break
                except Exception:
                    continue
            if not submitted:
                await page.press(selector, "Enter")

            await asyncio.sleep(4.0)
            body = ""
            try:
                body = await page.inner_text("body")
            except Exception:
                pass
            verdict, reason = _classify(200, page.url or "", body)
            result["status"] = verdict
            result["reason"] = reason
            result["url"] = page.url
            try:
                result["title"] = await page.title()
            except Exception:
                pass
            if self.screenshots:
                try:
                    result["screenshot"] = await page.screenshot(full_page=False)
                except Exception:
                    pass
        except Exception as exc:
            result["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            if context is not None:
                try:
                    await context.close()
                except Exception:
                    pass
        return result

    async def verify(self, bundle: Bundle, service: Optional[str] = None) -> dict[str, Any]:
        result: dict[str, Any] = {
            "logged_in": None,
            "title": None,
            "url": None,
            "screenshot": None,
            "error": None,
        }
        if not self.enabled:
            result["error"] = "browser backend disabled"
            return result

        await self.start()
        service = service or bundle.service()
        target = TARGETS.get(service)
        if not target:
            result["error"] = f"no browser target for service '{service}'"
            return result

        context = None
        try:
            context = await self._browser.new_context(
                viewport={"width": 1280, "height": 800},
                locale="en-US",
            )
            cookies = _pw_cookies(bundle, service)
            if cookies:
                await context.add_cookies(cookies)

            page = await context.new_page()
            page.set_default_timeout(self.timeout_ms)
            await page.goto(target, wait_until="domcontentloaded")
            await asyncio.sleep(2.5)

            url = page.url or ""
            title = await page.title()
            result["url"] = url
            result["title"] = title
            result["logged_in"] = not any(hint in url for hint in LOGGED_OUT_HINTS.get(service, ()))

            if service == "netflix" and result["logged_in"]:
                try:
                    models = await page.evaluate(
                        "() => window.netflix?.reactContext?.models?.userInfo?.data "
                        "|| window.netflix?.reactContext?.models?.account?.data || null"
                    )
                    if isinstance(models, dict):
                        result["email"] = models.get("email") or models.get("emailAddress")
                        result["country"] = models.get("countryOfSignup") or models.get("currentCountry")
                except Exception:
                    pass

            if self.screenshots:
                try:
                    result["screenshot"] = await page.screenshot(full_page=False)
                except Exception:
                    pass

        except Exception as exc:
            result["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            if context is not None:
                try:
                    await context.close()
                except Exception:
                    pass

        return result
