"""Data models shared across the bot."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Optional

SESSION_COOKIE = 0

# Primary cookies that identify / authenticate a session per service.
PRIMARY_KEYS = (
    "NetflixId", "SecureNetflixId", "sp_dc", "sp_key", "sessionid",
    "__Secure-next-auth.session-token", "openai-session", 
    "auth_token", "at-main"
)

NETFLIX_KEYS = {"NetflixId", "SecureNetflixId", "nfvdid", "flwssn", "clSharedContext", "udrg"}
SPOTIFY_KEYS = {"sp_dc", "sp_key", "sp_t", "sp_gaid", "sp_tid", "sp_landing", "sp_landingref"}
CHATGPT_KEYS = {"__Secure-next-auth.session-token", "openai-session"}
GROK_KEYS = {"auth_token", "ct0", "twid"}
PRIME_KEYS = {"at-main", "session-id", "session-token"}


@dataclass
class Cookie:
    name: str
    value: str
    domain: str = ""
    path: str = "/"
    secure: bool = True
    http_only: bool = False
    expires: int = SESSION_COOKIE  # unix seconds, 0 = session cookie
    host_only: bool = False

    def is_expired(self, now: Optional[float] = None) -> bool:
        if not self.expires:
            return False
        return self.expires <= (now if now is not None else time.time())

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "value": self.value,
            "domain": self.domain,
            "path": self.path,
            "secure": self.secure,
            "httpOnly": self.http_only,
            "expirationDate": self.expires or None,
            "hostOnly": self.host_only,
        }

    def to_netscape(self) -> str:
        domain = self.domain or ".netflix.com"
        if self.http_only and not domain.startswith("#HttpOnly_"):
            domain = "#HttpOnly_" + domain
        expires = int(self.expires) if self.expires else 0
        return "\t".join(
            [
                domain,
                "TRUE" if domain.lstrip("#HttpOnly_").startswith(".") else "FALSE",
                self.path or "/",
                "TRUE" if self.secure else "FALSE",
                str(expires),
                self.name,
                self.value,
            ]
        )


@dataclass
class Bundle:
    """One account = one set of cookies."""

    cookies: list[Cookie] = field(default_factory=list)
    label: str = ""
    source: str = "paste"

    # ---------- basic helpers ----------
    def as_dict(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for c in self.cookies:
            out[c.name] = c.value
        return out

    def get(self, name: str, default: Optional[str] = None) -> Optional[str]:
        for c in self.cookies:
            if c.name == name:
                return c.value
        return default

    def header(self, names: Optional[list[str]] = None) -> str:
        items = self.cookies if not names else [c for c in self.cookies if c.name in names]
        return "; ".join(f"{c.name}={c.value}" for c in items)

    def __len__(self) -> int:
        return len(self.cookies)

    # ---------- classification ----------
    def service(self) -> str:
        names = {c.name for c in self.cookies}
        domains = {c.domain.lower() for c in self.cookies if c.domain}
        
        if names & {"NetflixId", "SecureNetflixId"} or names & NETFLIX_KEYS:
            return "netflix"
        if "sp_dc" in names or names & SPOTIFY_KEYS:
            return "spotify"
        if names & CHATGPT_KEYS or any("openai" in d for d in domains):
            return "chatgpt"
        if names & GROK_KEYS or any("x.com" in d or "twitter" in d for d in domains):
            return "grok"
        if names & PRIME_KEYS or any("primevideo" in d or "amazon" in d for d in domains):
            return "prime"
            
        return "unknown"

    # ---------- expiry ----------
    def earliest_expiry(self) -> Optional[int]:
        stamps = [c.expires for c in self.cookies if c.expires]
        return min(stamps) if stamps else None

    def expired_cookies(self, now: Optional[float] = None) -> list[Cookie]:
        return [c for c in self.cookies if c.is_expired(now)]

    def is_expired(self, now: Optional[float] = None) -> bool:
        """A bundle counts as expired when its auth cookie is dead,
        or when every cookie in it has already expired."""
        auth = self.auth_cookie()
        if auth is not None:
            return auth.is_expired(now)
        if not self.cookies:
            return True
        return all(c.is_expired(now) for c in self.cookies)

    def auth_cookie(self) -> Optional[Cookie]:
        for name in PRIMARY_KEYS:
            for c in self.cookies:
                if c.name == name:
                    return c
        return None

    # ---------- export ----------
    def to_netscape(self) -> str:
        head = "# Netscape HTTP Cookie File"
        return "\n".join([head] + [c.to_netscape() for c in self.cookies])

    def to_json(self) -> str:
        return json.dumps([c.to_dict() for c in self.cookies], indent=2)

    def to_list_json(self) -> str:
        return json.dumps(self.cookies_json_obj(), separators=(",", ":"))

    def cookies_json_obj(self) -> list[dict[str, Any]]:
        return [c.to_dict() for c in self.cookies]

    def dedupe(self) -> None:
        seen: dict[str, Cookie] = {}
        for c in self.cookies:
            seen[c.name] = c
        self.cookies = list(seen.values())


@dataclass
class CheckResult:
    service: str = "unknown"
    status: str = "ERROR"  # ALIVE | FREE | DEAD | ERROR
    reason: str = ""
    http_status: Optional[int] = None
    latency_ms: int = 0
    bundle: Optional[Bundle] = None

    email: Optional[str] = None
    plan: Optional[str] = None
    country: Optional[str] = None
    user_guid: Optional[str] = None
    profiles: Optional[str] = None
    profile_count: Optional[int] = None
    next_billing: Optional[str] = None
    member_since: Optional[str] = None
    max_streams: Optional[str] = None
    quality: Optional[str] = None
    price: Optional[str] = None
    payment: Optional[str] = None
    hold: Optional[str] = None
    extra_members: Optional[str] = None
    display_name: Optional[str] = None

    nftoken: Optional[str] = None
    nftoken_expires: Optional[int] = None
    family_invite: Optional[str] = None

    browser_verified: Optional[str] = None
    screenshot: Optional[bytes] = None

    def label(self) -> str:
        if self.bundle and self.bundle.label:
            return self.bundle.label
        return self.email or self.user_guid or "account"

    def nftoken_links(self) -> list[tuple[str, str]]:
        if not self.nftoken:
            return []
        t = self.nftoken
        return [
            ("🖥️ PC", f"https://netflix.com/?nftoken={t}"),
            ("📱 Phone", f"https://netflix.com/unsupported?nftoken={t}"),
            ("📺 TV", f"https://netflix.com/tv2?nftoken={t}"),
        ]

    def session_id(self) -> Optional[str]:
        if not self.bundle:
            return None
        return self.bundle.get("NetflixId") or self.bundle.get("sp_dc") or self.bundle.get("__Secure-next-auth.session-token")

    def to_row(self, batch_id: int, user_id: int, checked_at: int) -> dict[str, Any]:
        b = self.bundle
        return {
            "batch_id": batch_id,
            "user_id": user_id,
            "service": self.service,
            "label": self.label(),
            "status": self.status,
            "reason": self.reason,
            "email": self.email,
            "plan": self.plan,
            "country": self.country,
            "user_guid": self.user_guid,
            "profiles": self.profiles,
            "next_billing": self.next_billing,
            "member_since": self.member_since,
            "max_streams": self.max_streams,
            "quality": self.quality,
            "price": self.price,
            "payment": self.payment,
            "hold": self.hold,
            "nftoken": self.nftoken,
            "nftoken_expires": self.nftoken_expires,
            "cookies_json": b.to_list_json() if b else "[]",
            "expires_at": b.earliest_expiry() if b else None,
            "checked_at": checked_at,
        }
