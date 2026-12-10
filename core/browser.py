from __future__ import annotations
import asyncio
import os
import shutil
from typing import Any, Optional
from .models import Bundle

DEFAULT_DOMAINS = {"netflix": ".netflix.com", "spotify": ".spotify.com", "instagram": ".instagram.com", "github": ".github.com", "deepseek": ".deepseek.com", "tiktok": ".tiktok.com", "twitter": ".x.com"}

TARGETS = {
    "netflix": "https://www.netflix.com/browse",
    "spotify": "https://open.spotify.com/",
    "instagram": "https://www.instagram.com/",
    "github": "https://github.com/",
    "deepseek": "https://chat.deepseek.com/",
    "tiktok": "https://www.tiktok.com/",
    "twitter": "https://x.com/home"
}

LOGGED_OUT_HINTS = {
    "netflix": ("/login",),
    "spotify": ("/login", "/signup", "accounts.spotify.com"),
    "instagram": ("/accounts/login", "/challenge/"),
    "github": ("/login", "/signup"),
    "deepseek": ("/sign_in", "/login"),
    "tiktok": ("/login",),
    "twitter": ("/i/flow/login", "/login")
}

def _pw_cookies(bundle: Bundle, service: str) -> list[dict[str, Any]]:
    default_domain = DEFAULT_DOMAINS.get(service, "")
    out = []
    for cookie in bundle.cookies:
        domain = cookie.domain or default_domain
        if domain.startswith("#HttpOnly_"): domain = domain[len("#HttpOnly_"):]
        if not domain: continue
        item = {"name": cookie.name, "value": cookie.value, "domain": domain, "path": cookie.path or "/", "secure": bool(cookie.secure), "httpOnly": bool(cookie.http_only)}
        if cookie.expires: item["expires"] = float(cookie.expires)
        out.append(item)
    return out

class BrowserVerifier:
    def __init__(self, mode: str = "none", cdp_url: str = "http://127.0.0.1:9222", timeout_ms: int = 45000, screenshots: bool = True):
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
        if not self.enabled or self._browser is not None: return
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            raise RuntimeError("playwright is not installed.")
        self._playwright = await async_playwright().start()
        if self.mode == "obscura":
            ws_url = self.cdp_url.replace("http://", "ws://").replace("https://", "wss://")
            if not ws_url.endswith("/devtools/browser"): ws_url = ws_url.rstrip("/") + "/devtools/browser"
            self._browser = await self._playwright.chromium.connect_over_cdp(ws_url)
        else:
            launch = {"headless": True, "args": ["--no-sandbox", "--disable-dev-shm-usage"]}
            exe = os.getenv("CHROMIUM_PATH", "").strip() or next((p for p in (shutil.which("chromium"), shutil.which("google-chrome")) if p), None)
            if exe: launch["executable_path"] = exe
            self._browser = await self._playwright.chromium.launch(**launch)

    async def close(self) -> None:
        try:
            if self._browser is not None: await self._browser.close()
        except Exception: pass
        self._browser = None
        try:
            if self._playwright is not None: await self._playwright.stop()
        except Exception: pass
        self._playwright = None

    async def verify(self, bundle: Bundle, service: Optional[str] = None) -> dict[str, Any]:
        result = {"logged_in": None, "title": None, "url": None, "screenshot": None, "error": None}
        if not self.enabled:
            result["error"] = "browser backend disabled"
            return result
        await self.start()
        service = service or bundle.service()
        target = TARGETS.get(service)
        if not target:
            result["error"] = f"no browser target for '{service}'"
            return result
        context = None
        try:
            context = await self._browser.new_context(viewport={"width": 1280, "height": 800}, locale="en-US")
            cookies = _pw_cookies(bundle, service)
            if cookies: await context.add_cookies(cookies)
            page = await context.new_page()
            page.set_default_timeout(self.timeout_ms)
            await page.goto(target, wait_until="domcontentloaded")
            await asyncio.sleep(3.0)
            url = page.url or ""
            result["url"] = url
            result["title"] = await page.title()
            result["logged_in"] = not any(hint in url for hint in LOGGED_OUT_HINTS.get(service, ()))
            if self.screenshots:
                try: result["screenshot"] = await page.screenshot(full_page=False)
                except Exception: pass
        except Exception as exc:
            result["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            if context is not None:
                try: await context.close()
                except Exception: pass
        return result
