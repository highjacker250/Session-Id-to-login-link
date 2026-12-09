"""Premium (custom) emoji ids used inside rich messages.

Telegram renders a `<tg-emoji>` / `RichTextCustomEmoji` only when the bot owner
has Telegram Premium (or the bot username was bought on Fragment). When that is
not the case the client falls back to `alternative_text`, so every entry here
carries a plain unicode fallback and nothing breaks either way.

The ids are opaque — the order below is what `EMOJI_IDS` in .env maps onto.
To re-assign them, either reorder that env value or edit `ORDER`.
"""
from __future__ import annotations

import os
from typing import Optional

# Order matters: EMOJI_IDS is parsed positionally against this list.
ORDER = (
    "netflix",
    "spotify",
    "alive",
    "free",
    "dead",
    "error",
    "key",
    "tv",
    "phone",
    "pc",
    "link",
    "cookie",
    "plan",
    "globe",
    "clock",
    "user",
    "stats",
    "import",
    "export",
    "filter",
    "search",
    "check",
    "refresh",
    "fire",
    "star",
    "gem",
    "lock",
    "unlock",
    "bolt",
    "shield",
    "sparkle",
    "play",
    "film",
    "mail",
    "card",
    "calendar",
    "trash",
    "settings",
    "info",
    "rocket",
    "crown",
    "target",
    "code",
    "copy",
    "download",
    "upload",
    "list",
    "warn",
    "question",
    "heart",
)

# What the bot prints when the custom emoji is not available.
FALLBACK = {
    "netflix": "🍿",
    "spotify": "🎧",
    "alive": "✅",
    "free": "🟡",
    "dead": "❌",
    "error": "⚠️",
    "key": "🔑",
    "tv": "📺",
    "phone": "📱",
    "pc": "🖥️",
    "link": "🔗",
    "cookie": "🍪",
    "plan": "📦",
    "globe": "🌍",
    "clock": "⏳",
    "user": "👤",
    "stats": "📊",
    "import": "📥",
    "export": "📤",
    "filter": "🔎",
    "search": "🔍",
    "check": "☑️",
    "refresh": "🔄",
    "fire": "🔥",
    "star": "⭐",
    "gem": "💎",
    "lock": "🔒",
    "unlock": "🔓",
    "bolt": "⚡",
    "shield": "🛡️",
    "sparkle": "✨",
    "play": "▶️",
    "film": "🎬",
    "mail": "📧",
    "card": "💳",
    "calendar": "🗓",
    "trash": "🧹",
    "settings": "⚙️",
    "info": "ℹ️",
    "rocket": "🚀",
    "crown": "👑",
    "target": "🎯",
    "code": "🔢",
    "copy": "📋",
    "download": "⬇️",
    "upload": "⬆️",
    "list": "📋",
    "warn": "⚠️",
    "question": "❓",
    "heart": "❤️",
}

# ids supplied by the user, in the same order as ORDER
_DEFAULT_IDS = (
    "6111778259374971023",
    "6111858858731248049",
    "6113661069958323609",
    "6111789872966540026",
    "6113841230951487983",
    "6114061055967632114",
    "6113756310858111612",
    "6111504695728020416",
    "6113780899545880882",
    "6113842351937952268",
    "6111860843006139089",
    "6113708572296616372",
    "6111622442256439526",
    "6111656466987358867",
    "6113796077960304750",
    "6113958681127163897",
    "6113897533677771141",
    "6114123268568914133",
    "6113694755386824673",
    "6114195969480334798",
    "6114094221705091516",
    "6111895091075356640",
    "6111431921802155977",
    "6113778932450858875",
    "6113736253360838502",
    "6111702792504612925",
    "6114121434617878726",
    "6111562879649979310",
    "6114023066981898357",
    "6113846101444402148",
    "6111586901402064691",
    "6111905716824447860",
    "6111526050305417244",
    "6114042089392053532",
    "6113645410507560592",
    "6114173163203991825",
    "6113663268981577878",
    "6113972652655779053",
    "6114088170096171679",
    "6113932687985089702",
    "6111520084595841240",
    "6111805583956908895",
    "6114088376254602136",
    "6111660547206298910",
    "6113794969858742749",
    "6113925438080293478",
    "6111591338103282201",
    "6113971321215916801",
    "6113952315985631461",
    "6111769725274953248",
)


def _ids_from_env() -> tuple[str, ...]:
    raw = os.getenv("EMOJI_IDS", "").strip()
    if not raw:
        return _DEFAULT_IDS
    items = tuple(part.strip() for part in raw.replace("\n", ",").split(",") if part.strip())
    if len(items) < len(ORDER):
        # pad the tail from the defaults so partial overrides still work
        items = items + _DEFAULT_IDS[len(items):]
    return items[: len(ORDER)]


EMOJI = dict(zip(ORDER, _ids_from_env()))


_DISABLED = False


def disable() -> None:
    """Called when Telegram rejects an id — every later card uses unicode."""
    global _DISABLED
    _DISABLED = True


def enabled() -> bool:
    return not _DISABLED and os.getenv("RICH_EMOJI", "yes").strip().lower() in (
        "1", "yes", "true", "on"
    )


def fallback(key: str) -> str:
    return FALLBACK.get(key, "•")


def emoji_id(key: str) -> Optional[str]:
    if not enabled():
        return None
    value = EMOJI.get(key)
    return value if value and value.isdigit() else None
