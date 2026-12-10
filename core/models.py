from __future__ import annotations
import json
import time
from dataclasses import dataclass, field
from typing import Any, Optional

SESSION_COOKIE = 0

# Primary cookies for multiple platforms
PRIMARY_KEYS = (
    "NetflixId", "SecureNetflixId", "sp_dc", "sp_key", 
    "__Secure-next-auth.session-token", "sessionid", "ds_user_id", # IG & DeepSeek
    "user_session", # GitHub
    "auth_token", "ct0", # Twitter/X
    "ttwid", "sid_tt", # TikTok
    "at-main", "session-token" # Amazon
)

@dataclass
class Cookie:
    name: str
    value: str
    domain: str = ""
    path: str = "/"
    secure: bool = True
    http_only: bool = False
    expires: int = SESSION_COOKIE
    host_only: bool = False

    def is_expired(self, now: Optional[float] = None) -> bool:
        if not self.expires: return False
        return self.expires <= (now if now is not None else time.time())

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "value": self.value, "domain": self.domain, "path": self.path, "secure": self.secure, "httpOnly": self.http_only, "expirationDate": self.expires or None, "hostOnly": self.host_only}

    def to_netscape(self) -> str:
        domain = self.domain or ""
        if self.http_only and not domain.startswith("#HttpOnly_"): domain = "#HttpOnly_" + domain
        expires = int(self.expires) if self.expires else 0
        return "\t".join([domain, "TRUE" if domain.lstrip("#HttpOnly_").startswith(".") else "FALSE", self.path or "/", "TRUE" if self.secure else "FALSE", str(expires), self.name, self.value])

@dataclass
class Bundle:
    cookies: list[Cookie] = field(default_factory=list)
    label: str = ""
    source: str = "paste"

    def as_dict(self) -> dict[str, str]:
        return {c.name: c.value for c in self.cookies}

    def get(self, name: str, default: Optional[str] = None) -> Optional[str]:
        for c in self.cookies:
            if c.name == name: return c.value
        return default

    def header(self, names: Optional[list[str]] = None) -> str:
        items = self.cookies if not names else [c for c in self.cookies if c.name in names]
        return "; ".join(f"{c.name}={c.value}" for c in items)

    def __len__(self) -> int:
        return len(self.cookies)

    def service(self) -> str:
        names = {c.name for c in self.cookies}
        domains = {c.domain.lower() for c in self.cookies if c.domain}
        domain_str = " ".join(domains)
        
        if names & {"NetflixId", "SecureNetflixId"}: return "netflix"
        if "sp_dc" in names: return "spotify"
        if "user_session" in names or "github" in domain_str: return "github"
        if "sessionid" in names and "ds_user_id" in names or "instagram" in domain_str: return "instagram"
        if "sessionid" in names and "ttwid" in names or "tiktok" in domain_str: return "tiktok"
        if "__Secure-next-auth" in str(names) or "deepseek" in domain_str: return "deepseek"
        if "auth_token" in names and "ct0" in names or "x.com" in domain_str or "twitter" in domain_str: return "twitter"
        if "at-main" in names or "amazon" in domain_str: return "amazon"
        return "unknown"

    def earliest_expiry(self) -> Optional[int]:
        stamps = [c.expires for c in self.cookies if c.expires]
        return min(stamps) if stamps else None

    def is_expired(self, now: Optional[float] = None) -> bool:
        auth = self.auth_cookie()
        if auth is not None: return auth.is_expired(now)
        if not self.cookies: return True
        return all(c.is_expired(now) for c in self.cookies)

    def auth_cookie(self) -> Optional[Cookie]:
        for name in PRIMARY_KEYS:
            for c in self.cookies:
                if c.name == name: return c
        return None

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
        seen = {}
        for c in self.cookies: seen[c.name] = c
        self.cookies = list(seen.values())

@dataclass
class CheckResult:
    service: str = "unknown"
    status: str = "ERROR"
    reason: str = ""
    http_status: Optional[int] = None
    latency_ms: int = 0
    bundle: Optional[Bundle] = None
    email: Optional[str] = None
    plan: Optional[str] = None
    country: Optional[str] = None
    user_guid: Optional[str] = None
    profiles: Optional[str] = None
    next_billing: Optional[str] = None
    nftoken: Optional[str] = None
    nftoken_expires: Optional[int] = None
    family_invite: Optional[str] = None
    browser_verified: Optional[str] = None
    screenshot: Optional[bytes] = None

    def label(self) -> str:
        if self.bundle and self.bundle.label: return self.bundle.label
        return self.email or self.user_guid or "account"

    def nftoken_links(self) -> list[tuple[str, str]]:
        if not self.nftoken: return []
        t = self.nftoken
        if self.service == "netflix":
            return [("🖥️ PC", f"https://netflix.com/?nftoken={t}"), ("📱 Phone", f"https://netflix.com/unsupported?nftoken={t}"), ("📺 TV", f"https://netflix.com/tv2?nftoken={t}")]
        return []

    def session_id(self) -> Optional[str]:
        if not self.bundle: return None
        return self.bundle.get("NetflixId") or self.bundle.get("sp_dc") or self.bundle.get("sessionid")

    def to_row(self, batch_id: int, user_id: int, checked_at: int) -> dict[str, Any]:
        b = self.bundle
        return {
            "batch_id": batch_id, "user_id": user_id, "service": self.service, "label": self.label(), "status": self.status, "reason": self.reason,
            "email": self.email, "plan": self.plan, "country": self.country, "user_guid": self.user_guid, "profiles": self.profiles,
            "next_billing": self.next_billing, "nftoken": self.nftoken, "nftoken_expires": self.nftoken_expires,
            "cookies_json": b.to_list_json() if b else "[]", "expires_at": b.earliest_expiry() if b else None, "checked_at": checked_at,
        }
