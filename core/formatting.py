"""Telegram-facing rendering (HTML)."""
from __future__ import annotations

import html
from datetime import datetime, timezone
from typing import Any, Optional

from .models import CheckResult

STATUS_ICON = {"ALIVE": "✅", "FREE": "🟡", "DEAD": "❌", "ERROR": "⚠️"}
STATUS_TEXT = {
    "ALIVE": "ALIVE · active plan",
    "FREE": "FREE · valid session, no plan",
    "DEAD": "DEAD",
    "ERROR": "ERROR",
}

COUNTRY_FLAGS = {
    "US": "🇺🇸", "GB": "🇬🇧", "UK": "🇬🇧", "CA": "🇨🇦", "AU": "🇦🇺", "DE": "🇩🇪",
    "FR": "🇫🇷", "IN": "🇮🇳", "PK": "🇵🇰", "BD": "🇧🇩", "BR": "🇧🇷", "MX": "🇲🇽",
    "IT": "🇮🇹", "ES": "🇪🇸", "NL": "🇳🇱", "SE": "🇸🇪", "NO": "🇳🇴", "DK": "🇩🇰",
    "JP": "🇯🇵", "KR": "🇰🇷", "SG": "🇸🇬", "MY": "🇲🇾", "ID": "🇮🇩", "PH": "🇵🇭",
    "TR": "🇹🇷", "AE": "🇦🇪", "SA": "🇸🇦", "EG": "🇪🇬", "ZA": "🇿🇦", "NG": "🇳🇬",
    "AR": "🇦🇷", "CL": "🇨🇱", "CO": "🇨🇴", "PE": "🇵🇪", "PL": "🇵🇱", "PT": "🇵🇹",
    "RU": "🇷🇺", "UA": "🇺🇦", "IE": "🇮🇪", "CH": "🇨🇭", "AT": "🇦🇹", "BE": "🇧🇪",
}


def esc(value: Any) -> str:
    return html.escape(str(value)) if value is not None else ""


def flag(country: Optional[str]) -> str:
    if not country:
        return ""
    return COUNTRY_FLAGS.get(country.upper(), "")


def human_ts(ts: Optional[int]) -> str:
    if not ts:
        return "-"
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    except Exception:
        return "-"


def human_left(ts: Optional[int]) -> str:
    if not ts:
        return "-"
    seconds = int(ts) - int(datetime.now(tz=timezone.utc).timestamp())
    if seconds <= 0:
        return "expired"
    hours, rem = divmod(seconds, 3600)
    minutes = rem // 60
    if hours >= 24:
        return f"{hours // 24}d {hours % 24}h"
    return f"{hours}h {minutes}m"


def card(result: CheckResult, index: Optional[int] = None) -> str:
    icon = STATUS_ICON.get(result.status, "•")
    title = f"{icon} <b>{esc(result.service.capitalize())}</b> — {esc(STATUS_TEXT.get(result.status, result.status))}"
    lines = [title]
    if index is not None:
        lines.append(f"<i>#{index}</i>")
    if result.bundle and result.bundle.label:
        lines.append(f"🏷 <code>{esc(result.bundle.label)}</code>")
    if result.email:
        lines.append(f"📧 <code>{esc(result.email)}</code>")
    if result.country:
        lines.append(f"🌍 {esc(result.country)} {flag(result.country)}")
    if result.plan:
        plan_line = f"📦 {esc(result.plan)}"
        extras = []
        if result.max_streams:
            extras.append(f"{esc(result.max_streams)} streams")
        if result.quality:
            extras.append(esc(result.quality))
        if result.price:
            extras.append(esc(result.price))
        if extras:
            plan_line += " · " + " · ".join(extras)
        lines.append(plan_line)
    if result.next_billing:
        lines.append(f"🔁 Next billing: {esc(result.next_billing)}")
    if result.member_since:
        lines.append(f"🗓 Member since: {esc(result.member_since)}")
    if result.profiles:
        lines.append(f"👤 Profiles: {esc(result.profiles)}")
    if result.payment:
        lines.append(f"💳 Payment: {esc(result.payment)}")
    if result.hold:
        lines.append(f"⏸ Hold: {esc(result.hold)}")
    if result.family_invite:
        lines.append(f"👨‍👩‍👧 Family invite: {esc(result.family_invite)}")

    session_id = result.session_id()
    if session_id:
        label = "NetflixId" if result.service == "netflix" else "sp_dc"
        lines.append(f"🔑 {label}: <code>{esc(session_id)}</code>")

    if result.nftoken:
        lines.append(
            f"🎟 NFToken: <code>{esc(result.nftoken)}</code> "
            f"({esc(human_left(result.nftoken_expires))})"
        )
    elif result.status == "ALIVE" and result.service == "netflix":
        lines.append("🎟 NFToken: not created")

    if result.browser_verified:
        lines.append(f"🌐 Browser: {esc(result.browser_verified)}")
    if result.reason and result.status in ("DEAD", "ERROR"):
        lines.append(f"ℹ️ {esc(result.reason)}")
    if not result.bundle or len(result.bundle) == 0:
        lines.append("<i>no cookies</i>")
    return "\n".join(lines)


def row_card(row: dict[str, Any]) -> str:
    icon = STATUS_ICON.get(row.get("status"), "•")
    lines = [
        f"{icon} <b>{(row.get('service') or '').capitalize()}</b> — "
        f"{esc(STATUS_TEXT.get(row.get('status'), row.get('status')))} "
        f"<i>(#{row.get('id')})</i>"
    ]
    if row.get("label"):
        lines.append(f"🏷 <code>{esc(row['label'])}</code>")
    if row.get("email"):
        lines.append(f"📧 <code>{esc(row['email'])}</code>")
    if row.get("country"):
        lines.append(f"🌍 {esc(row['country'])} {flag(row['country'])}")
    if row.get("plan"):
        lines.append(f"📦 {esc(row['plan'])}")
    if row.get("profiles"):
        lines.append(f"👤 {esc(row['profiles'])}")
    if row.get("nftoken"):
        lines.append(f"🎟 <code>{esc(row['nftoken'])}</code>")
    if row.get("reason") and row.get("status") in ("DEAD", "ERROR"):
        lines.append(f"ℹ️ {esc(row['reason'])}")
    return "\n".join(lines)


def summary(results: list[CheckResult], elapsed: float = 0) -> str:
    alive = sum(1 for r in results if r.status == "ALIVE")
    free = sum(1 for r in results if r.status == "FREE")
    dead = sum(1 for r in results if r.status == "DEAD")
    error = sum(1 for r in results if r.status == "ERROR")
    tokens = sum(1 for r in results if r.nftoken)
    parts = [
        f"<b>Done</b> · {len(results)} checked in {elapsed:.1f}s",
        f"✅ alive <b>{alive}</b> · 🟡 free <b>{free}</b> · ❌ dead <b>{dead}</b> · ⚠️ error <b>{error}</b>",
    ]
    if tokens:
        parts.append(f"🎟 NFTokens generated: <b>{tokens}</b>")
    return "\n".join(parts)


def progress(done: int, total: int) -> str:
    filled = int(10 * done / max(total, 1))
    return f"⏳ Checking… <code>{'█' * filled}{'░' * (10 - filled)}</code> {done}/{total}"
