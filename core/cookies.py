"""Cookie parsing: Netscape, JSON (cookie-editor / editthiscookie), raw header text.

Accepts a single account or many accounts in one blob, then splits into bundles.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Iterable, Optional
from urllib.parse import unquote

from .models import Bundle, Cookie

# Only true session identifiers start a new bundle. SecureNetflixId / sp_key are
# companions of these and must never split a single account into two.
PRIMARY_ORDER = ("NetflixId", "sp_dc")

_RAW_PAIR_RE = re.compile(r"\s*([A-Za-z0-9_\-\.\[\]]+)\s*[=:]\s*(\"[^\"]*\"|'[^']*'|[^;\s,]+)")


def _maybe_unquote(value: str) -> str:
    if "%" not in value:
        return value
    try:
        decoded = unquote(value)
    except Exception:
        return value
    # keep the original when decoding produced control chars / lost data
    if not decoded or any(ord(ch) < 32 for ch in decoded):
        return value
    return decoded


def _clean_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value).strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1]
    return _maybe_unquote(text)


def _clean_name(value: Any) -> str:
    return str(value or "").strip().strip("\"'")


def _as_int(value: Any) -> int:
    try:
        ivalue = int(float(value))
    except (TypeError, ValueError):
        return 0
    # milliseconds -> seconds
    if ivalue > 10**12:
        ivalue //= 1000
    return ivalue


# --------------------------------------------------------------------------- #
# JSON
# --------------------------------------------------------------------------- #
def _cookies_from_json_items(items: Iterable[Any]) -> list[Cookie]:
    out: list[Cookie] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = _clean_name(item.get("name") or item.get("Name") or item.get("key"))
        if not name:
            continue
        value = _clean_value(item.get("value", item.get("Value")))
        expires = _as_int(
            item.get("expirationDate")
            or item.get("expires")
            or item.get("expiration")
            or item.get("expiry")
            or 0
        )
        out.append(
            Cookie(
                name=name,
                value=value,
                domain=str(item.get("domain") or item.get("host") or ""),
                path=str(item.get("path") or "/"),
                secure=bool(item.get("secure", True)),
                http_only=bool(item.get("httpOnly", False)),
                expires=expires,
                host_only=bool(item.get("hostOnly", False)),
            )
        )
    return out


def _from_json(data: Any) -> Optional[list[Cookie]]:
    # Cookie-Editor / EditThisCookie array
    if isinstance(data, list):
        cookies = _cookies_from_json_items(data)
        return cookies or None

    if isinstance(data, dict):
        # Playwright storageState
        if isinstance(data.get("cookies"), list):
            cookies = _cookies_from_json_items(data["cookies"])
            return cookies or None
        # {"cookie": "a=b; c=d"} wrapper
        for key in ("cookie", "cookies_string", "header", "Cookie"):
            if isinstance(data.get(key), str) and "=" in data[key]:
                parsed = _from_raw(data[key])
                if parsed:
                    return parsed
        # flat {"NetflixId": "...", ...}
        flat = {
            k: v
            for k, v in data.items()
            if isinstance(v, (str, int, float)) and not isinstance(v, bool)
        }
        if flat:
            return [
                Cookie(name=_clean_name(k), value=_clean_value(v))
                for k, v in flat.items()
                if _clean_name(k)
            ]
    return None


# --------------------------------------------------------------------------- #
# Netscape
# --------------------------------------------------------------------------- #
def _from_netscape(text: str) -> Optional[list[Cookie]]:
    out: list[Cookie] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#") and not line.startswith("#HttpOnly_"):
            continue  # comment / header
        http_only = False
        if line.startswith("#HttpOnly_"):
            http_only = True
            line = line[len("#HttpOnly_"):]
            if not line.strip():
                continue
        parts = line.split("\t")
        if len(parts) < 7:
            parts = re.split(r"\s{2,}|\t", line)
            if len(parts) < 7:
                parts = line.split()
            if len(parts) < 7:
                continue
        domain, _tail, path, secure, expires, name, value = parts[:7]
        name = _clean_name(name)
        if not name:
            continue
        out.append(
            Cookie(
                name=name,
                value=_clean_value(value),
                domain=domain.strip(),
                path=path.strip() or "/",
                secure=secure.strip().upper() == "TRUE",
                http_only=http_only or domain.lower().startswith("#httponly_"),
                expires=_as_int(expires),
            )
        )
    return out or None


# --------------------------------------------------------------------------- #
# Raw header text
# --------------------------------------------------------------------------- #
def _from_raw(text: str) -> Optional[list[Cookie]]:
    cleaned = text.strip()
    if not cleaned:
        return None
    # strip common prefixes
    cleaned = re.sub(r"^(cookie|set-cookie)\s*:\s*", "", cleaned, flags=re.IGNORECASE)
    out: list[Cookie] = []
    for block in re.split(r"[;\n\r]+", cleaned):
        block = block.strip().rstrip(",")
        if not block or "=" not in block:
            continue
        name, _, value = block.partition("=")
        name = _clean_name(name)
        if not name or " " in name:
            continue
        out.append(Cookie(name=name, value=_clean_value(value)))
    return out or None


# --------------------------------------------------------------------------- #
# Bundle splitting
# --------------------------------------------------------------------------- #
def _primary_signature(cookies: list[Cookie]) -> str:
    by_name = {c.name: c.value for c in cookies}
    for key in PRIMARY_ORDER:
        if by_name.get(key):
            return f"{key}:{by_name[key]}"
    return "|".join(sorted(f"{c.name}={c.value}" for c in cookies))


def _bundle_hash(bundle: Bundle) -> str:
    """Unique fingerprint for a cookie set — used to drop duplicate bundles."""
    pairs = sorted((c.name, c.value) for c in bundle.cookies if c.name and c.value)
    return hashlib.sha256(str(pairs).encode("utf-8")).hexdigest()[:16]


def dedupe_bundles(bundles: list[Bundle]) -> list[Bundle]:
    """Drop bundles whose cookie fingerprint already appeared in the list."""
    seen: set[str] = set()
    out: list[Bundle] = []
    for bundle in bundles:
        fingerprint = _bundle_hash(bundle)
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        out.append(bundle)
    return out


def split_bundles(cookies: list[Cookie], label_prefix: str = "", source: str = "paste") -> list[Bundle]:
    """Split a flat cookie list into one bundle per session.

    Cookies are walked in file order: each time a primary session cookie shows
    up, a new account starts and every following companion cookie belongs to it.
    That matches how browsers and cookie tools actually dump combined files.
    """
    if not cookies:
        return []

    if not any(c.name in PRIMARY_ORDER for c in cookies):
        bundle = Bundle(cookies=cookies, label=label_prefix, source=source)
        bundle.dedupe()
        return [bundle]

    groups: list[list[Cookie]] = []
    current: list[Cookie] = []
    current_primary: Optional[str] = None

    for cookie in cookies:
        if cookie.name in PRIMARY_ORDER:
            if current_primary is not None:
                groups.append(current)
                current = []
            current_primary = cookie.value
        current.append(cookie)
    if current:
        groups.append(current)

    # A leading block without a primary cookie (e.g. nfvdid dumped first)
    # belongs to the next account, not to a phantom one.
    if len(groups) > 1 and not any(c.name in PRIMARY_ORDER for c in groups[0]):
        groups[1] = groups[0] + groups[1]
        groups.pop(0)

    bundles: list[Bundle] = []
    total = len(groups)
    for idx, group in enumerate(groups, start=1):
        label = label_prefix
        if total > 1:
            label = f"{label_prefix}#{idx}" if label_prefix else f"account-{idx}"
        bundle = Bundle(cookies=group, label=label or "", source=source)
        bundle.dedupe()
        bundles.append(bundle)
    return bundles


def parse_cookie_text(text: str, source: str = "paste", label: str = "") -> list[Bundle]:
    """Best-effort parse of any supported cookie format."""
    if not text or not text.strip():
        return []
    text = text.strip()

    cookies: Optional[list[Cookie]] = None

    # 1) JSON
    if text[0] in "[{":
        try:
            cookies = _from_json(json.loads(text))
        except Exception:
            cookies = None

    # 2) Netscape
    if not cookies:
        cookies = _from_netscape(text)

    # 3) Raw header
    if not cookies:
        cookies = _from_raw(text)

    if not cookies:
        return []

    # Drop obviously non-cookie noise for raw parses
    cookies = [c for c in cookies if c.name and c.value]
    return split_bundles(cookies, label_prefix=label, source=source)


def parse_many(text_blocks: list[tuple[str, str]]) -> list[Bundle]:
    """Parse several (label, text) chunks, e.g. one per file in a zip."""
    out: list[Bundle] = []
    for label, text in text_blocks:
        out.extend(parse_cookie_text(text, source="file", label=label))
    return out


def filter_alive_locally(bundles: list[Bundle], service: str = "") -> tuple[list[Bundle], list[Bundle]]:
    """Split into (usable, locally-expired) without any network call."""
    alive, dead = [], []
    for b in bundles:
        if service and b.service() != service:
            dead.append(b)
            continue
        (dead if b.is_expired() else alive).append(b)
    return alive, dead
