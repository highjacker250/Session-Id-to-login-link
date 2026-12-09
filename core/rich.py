"""Rich messages (Bot API 10.1+) — structured cards with premium emoji.

Everything degrades on its own:
  1. full rich card (headings, blockquotes, in-message buttons)
  2. same card without the in-message button block (older Bot API)
  3. plain HTML message with a classic inline keyboard

Set RICH=no in .env to go straight to (3).
"""
from __future__ import annotations

import os
from typing import Any, Iterable, Optional, Sequence

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest

try:  # Bot API 10.1+ types — older aiogram installs simply lose rich cards
    from aiogram.types import (
        InputRichBlockBlockQuotation,
        InputRichBlockButtons,
        InputRichBlockDivider,
        InputRichBlockParagraph,
        InputRichBlockSectionHeading,
        InputRichMessage,
        RichMessageButton,
        RichTextCustomEmoji,
    )

    AVAILABLE = True
except ImportError:  # pragma: no cover
    AVAILABLE = False
    InputRichBlockBlockQuotation = InputRichBlockButtons = InputRichBlockDivider = None  # type: ignore
    InputRichBlockParagraph = InputRichBlockSectionHeading = InputRichMessage = None  # type: ignore
    RichMessageButton = RichTextCustomEmoji = None  # type: ignore

from . import emoji as premium
from .formatting import STATUS_ICON, STATUS_TEXT, esc, flag, human_left, human_ts
from .models import CheckResult

# Known proxy source repos for display
SOURCE_URLS = {
    "speedx-http": "https://github.com/TheSpeedX/PROXY-List",
    "speedx-socks5": "https://github.com/TheSpeedX/PROXY-List",
    "dinoz0rg-http": "https://github.com/dinoz0rg/proxy-list",
    "dinoz0rg-socks5": "https://github.com/dinoz0rg/proxy-list",
    "kangproxy-http": "https://github.com/officialputuid/KangProxy",
    "kangproxy-socks5": "https://github.com/officialputuid/KangProxy",
    "komutan-http": "https://github.com/komutan234/Proxy-List-Free",
    "komutan-socks5": "https://github.com/komutan234/Proxy-List-Free",
    "thordata-all": "https://github.com/Thordata/awesome-free-proxy-list",
}

# --------------------------------------------------------------------------- #
# small builders
# --------------------------------------------------------------------------- #
def icon(key: str) -> Any:
    """Premium emoji when available, unicode otherwise."""
    emoji_id = premium.emoji_id(key)
    label = premium.fallback(key)
    if not emoji_id:
        return label
    return RichTextCustomEmoji(custom_emoji_id=emoji_id, alternative_text=label)


def _text(*parts: Any) -> Any:
    if len(parts) == 1 and isinstance(parts[0], str):
        return parts[0]
    return [p for p in parts if p not in (None, "")]


def para(*parts: Any) -> InputRichBlockParagraph:
    return InputRichBlockParagraph(text=_text(*parts))


def head(*parts: Any, size: int = 2) -> InputRichBlockSectionHeading:
    return InputRichBlockSectionHeading(text=_text(*parts), size=size)


def quote(*parts: Any, credit: Optional[str] = None) -> InputRichBlockBlockQuotation:
    return InputRichBlockBlockQuotation(blocks=[para(*parts)], credit=credit)


def divider() -> InputRichBlockDivider:
    return InputRichBlockDivider()


def button_row(*buttons: RichMessageButton, align: Optional[str] = None) -> InputRichBlockButtons:
    block = InputRichBlockButtons(buttons=list(buttons))
    if align:
        block.align = align
    return block


def url_button(text: Any, url: str, style: Optional[str] = None) -> RichMessageButton:
    return RichMessageButton(text=text, url=url, style=style)


def cb_button(text: Any, data: str, style: Optional[str] = None) -> RichMessageButton:
    return RichMessageButton(text=text, callback_data=data, style=style)


# --------------------------------------------------------------------------- #
# config
# --------------------------------------------------------------------------- #
def rich_enabled() -> bool:
    return os.getenv("RICH", "yes").strip().lower() in ("1", "yes", "true", "on")


def rich_buttons_enabled() -> bool:
    return os.getenv("RICH_BUTTONS", "yes").strip().lower() in ("1", "yes", "true", "on")


# --------------------------------------------------------------------------- #
# sender with graceful degradation
# --------------------------------------------------------------------------- #
async def send_rich(
    bot: Bot,
    chat_id: int,
    blocks: Sequence[Any],
    reply_markup: Any = None,
    fallback_html: str = "",
    disable_preview: bool = True,
):
    """Send rich blocks; fall back to plain HTML when the API/client can't."""
    if AVAILABLE and rich_enabled() and blocks:
        try:
            return await bot.send_rich_message(
                chat_id=chat_id,
                rich_message=InputRichMessage(blocks=list(blocks)),
                reply_markup=reply_markup,
            )
        except TelegramBadRequest:
            premium.disable()  # a rejected emoji id must not kill every later card
            stripped = [b for b in blocks if not isinstance(b, InputRichBlockButtons)]
            if len(stripped) != len(blocks):
                try:
                    return await bot.send_rich_message(
                        chat_id=chat_id,
                        rich_message=InputRichMessage(blocks=stripped),
                        reply_markup=reply_markup,
                    )
                except TelegramAPIError:
                    pass
        except TelegramAPIError:
            pass

    if fallback_html:
        return await bot.send_message(
            chat_id=chat_id,
            text=fallback_html,
            reply_markup=reply_markup,
            disable_web_page_preview=disable_preview,
        )
    return None


# --------------------------------------------------------------------------- #
# cards
# --------------------------------------------------------------------------- #
def account_blocks(result: CheckResult, index: Optional[int] = None) -> list[Any]:
    if not AVAILABLE:
        return []
    service_key = "spotify" if result.service == "spotify" else "netflix"
    status_key = {"ALIVE": "alive", "FREE": "free", "DEAD": "dead", "ERROR": "error"}.get(
        result.status, "info"
    )
    title = f" · {STATUS_TEXT.get(result.status, result.status)}"
    blocks: list[Any] = [
        head(icon(service_key), f" {result.service.capitalize()}", title, size=2),
    ]

    ident = []
    if index is not None:
        ident.append(f"#{index}  ")
    if result.bundle and result.bundle.label:
        ident.append(result.bundle.label)
    if result.email:
        ident.append(result.email)
    if ident:
        blocks.append(para(icon("mail"), "  ", " · ".join(ident)))

    facts: list[Any] = []
    if result.country:
        facts += [flag(result.country), f" {result.country}"]
    if result.plan:
        if facts:
            facts.append("   ")
        facts += [icon("plan"), f" {result.plan}"]
    if result.max_streams:
        facts.append(f" · {result.max_streams} streams")
    if result.quality:
        facts.append(f" · {result.quality}")
    if result.price:
        facts.append(f" · {result.price}")
    if facts:
        blocks.append(para(*facts))

    dates: list[Any] = []
    if result.next_billing:
        dates += [icon("calendar"), f" next billing {result.next_billing}"]
    if result.member_since:
        dates += ["   ", icon("clock"), f" member since {result.member_since}"]
    if dates:
        blocks.append(para(*dates))

    if result.profiles:
        blocks.append(para(icon("user"), f"  {result.profiles}"))

    if result.payment:
        blocks.append(para(icon("card"), f"  {result.payment}"))

    credit = result.reason or None
    if result.hold:
        credit = f"hold: {result.hold}" + (f" · {credit}" if credit else "")
    blocks.append(quote(icon(status_key), f"  {STATUS_TEXT.get(result.status, result.status)}", credit=credit))
    blocks.append(divider())

    session_id = result.session_id()
    if session_id:
        label = "NetflixId" if result.service == "netflix" else "sp_dc"
        blocks.append(para(icon("key"), f"  {label}: ", _code(session_id)))

    if result.nftoken:
        blocks.append(
            para(
                icon("link"),
                "  NFToken: ",
                _code(result.nftoken),
                f"  ({human_left(result.nftoken_expires)})",
            )
        )
    elif result.status == "ALIVE" and result.service == "netflix":
        blocks.append(para(icon("clock"), "  NFToken: not created"))

    expiry = result.bundle.earliest_expiry() if result.bundle else None
    if expiry:
        blocks.append(para(icon("clock"), f"  cookie expires {human_ts(expiry)} · {human_left(expiry)}"))

    if result.browser_verified:
        blocks.append(para(icon("shield"), f"  browser: {result.browser_verified}"))
    if result.family_invite:
        blocks.append(para(icon("user"), "  family invite: ", _code(result.family_invite)))
    return blocks


def account_rich_buttons(result: CheckResult, index: int) -> Optional[InputRichBlockButtons]:
    if not AVAILABLE or not rich_buttons_enabled():
        return None
    buttons: list[RichMessageButton] = []
    links = result.nftoken_links()
    styles = ("primary", "success", "danger")
    for pos, (label, url) in enumerate(links):
        buttons.append(url_button(f"{_plain(label)} login", url, styles[pos % len(styles)]))
    if result.service == "netflix":
        buttons.append(cb_button(f"{_plain_label('code')} TV code", f"tvc:{index}", "primary"))
    if buttons:
        return button_row(*buttons)
    return None


def summary_blocks(results: list[CheckResult], elapsed: float = 0.0) -> list[Any]:
    if not AVAILABLE:
        return []
    alive = sum(1 for r in results if r.status == "ALIVE")
    free = sum(1 for r in results if r.status == "FREE")
    dead = sum(1 for r in results if r.status == "DEAD")
    error = sum(1 for r in results if r.status == "ERROR")
    tokens = sum(1 for r in results if r.nftoken)
    blocks = [
        head(icon("stats"), " Check finished", size=2),
        para(f"{len(results)} accounts in {elapsed:.1f}s"),
        para(
            icon("alive"), f" alive {alive}    ",
            icon("free"), f" free {free}    ",
            icon("dead"), f" dead {dead}    ",
            icon("error"), f" error {error}",
        ),
    ]
    if tokens:
        blocks.append(para(icon("link"), f"  {tokens} NFToken link(s) generated"))
    return blocks


def picker_blocks(results: list[CheckResult], page: int, per_page: int = 8) -> list[Any]:
    if not AVAILABLE:
        return []
    start = page * per_page
    chunk = results[start : start + per_page]
    blocks = [
        head(icon("target"), " Pick an account", size=2),
        para(f"page {page + 1} · {len(results)} loaded"),
    ]
    for offset, result in enumerate(chunk):
        number = start + offset + 1
        status_key = {"ALIVE": "alive", "FREE": "free", "DEAD": "dead", "ERROR": "error"}.get(
            result.status, "info"
        )
        who = result.email or (result.bundle.label if result.bundle else "") or "account"
        bits: list[Any] = [icon(status_key), f" {number}. {who}"]
        if result.plan:
            bits.append(f" · {result.plan}")
        if result.country:
            bits.append(f" · {result.country}")
        blocks.append(para(*bits))
    return blocks


def filter_blocks() -> list[Any]:
    if not AVAILABLE:
        return []
    return [
        head(icon("filter"), " Filter saved accounts", size=2),
        para("Pick a filter — results are read from the local store."),
    ]


def help_blocks() -> list[Any]:
    if not AVAILABLE:
        return []
    return [
        head(icon("cookie"), " Cookie tool-bot", size=2),
        para("Import any cookie / session id, check it, and get one-click login links."),
        quote(
            "/check — paste cookies or send .txt / .json / .zip\n"
            "/accounts — pick an account to log in\n"
            "/tvlogin — TV code sign-in\n"
            "/filter — filter by plan / expiry / status\n"
            "/export — txt, json, csv, netscape, links",
            credit="commands",
        ),
    ]


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _code(value: str) -> Any:
    from aiogram.types import RichTextCode

    return RichTextCode(text=str(value))


def _plain(label: str) -> str:
    return label.split(" ", 1)[-1] if " " in label else label


def _plain_label(key: str) -> str:
    return premium.fallback(key)


def plain_card(result: CheckResult, index: Optional[int] = None) -> str:
    """HTML fallback used when rich messages are unavailable."""
    from .formatting import card

    return card(result, index)


def plain_summary(results: list[CheckResult], elapsed: float = 0.0) -> str:
    from .formatting import summary

    return summary(results, elapsed)


# --------------------------------------------------------------------------- #
# stored-account cards (rows from SQLite, not live CheckResult)
# --------------------------------------------------------------------------- #
def account_row_blocks(row: dict[str, Any], number: Optional[int] = None) -> list[Any]:
    if not AVAILABLE:
        return []
    from .formatting import STATUS_TEXT, flag, human_left, human_ts

    status = row.get("status") or "ERROR"
    status_key = {"ALIVE": "alive", "FREE": "free", "DEAD": "dead", "ERROR": "error"}.get(
        status, "info"
    )
    service_key = "spotify" if (row.get("service") or "") == "spotify" else "netflix"
    title = f" · {STATUS_TEXT.get(status, status)}"
    blocks: list[Any] = [head(icon(service_key), f" {(row.get('service') or '').capitalize()}", title, size=2)]

    ident: list[Any] = []
    if number is not None:
        ident.append(f"#{number}  ")
    for key in ("label", "email"):
        if row.get(key):
            ident.append(str(row[key]))
            ident.append("  ")
    if ident:
        blocks.append(para(icon("mail"), "  ", *ident[:-1]))

    facts: list[Any] = []
    if row.get("country"):
        facts += [flag(row["country"]), f" {row['country']}"]
    if row.get("plan"):
        if facts:
            facts.append("   ")
        facts += [icon("plan"), f" {row['plan']}"]
    if row.get("profiles"):
        facts.append(f" · {row['profiles']}")
    if facts:
        blocks.append(para(*facts))

    if row.get("next_billing"):
        blocks.append(para(icon("calendar"), f"  next billing {row['next_billing']}"))

    expiry = row.get("expires_at")
    if expiry:
        blocks.append(
            para(icon("clock"), f"  cookies expire {human_ts(expiry)} · {human_left(expiry)}")
        )

    if row.get("nftoken"):
        blocks.append(
            para(icon("link"), "  NFToken: ", _code(row["nftoken"]),
                 f"  ({human_left(row.get('nftoken_expires'))})")
        )
    else:
        blocks.append(para(icon("clock"), "  NFToken: not generated yet"))

    blocks.append(quote(icon(status_key), f"  {STATUS_TEXT.get(status, status)}",
                        credit=row.get("reason") or None))
    return blocks


def account_row_buttons(row: dict[str, Any], has_nftoken: bool) -> Optional[InputRichBlockButtons]:
    """Login links for a stored account (rich in-message buttons)."""
    if not AVAILABLE or not rich_buttons_enabled():
        return None
    buttons: list[RichMessageButton] = []
    if has_nftoken and row.get("nftoken"):
        token = row["nftoken"]
        buttons.append(url_button("PC login", f"https://netflix.com/?nftoken={token}", "primary"))
        buttons.append(
            url_button("Phone login", f"https://netflix.com/unsupported?nftoken={token}", "success")
        )
        buttons.append(url_button("TV login", f"https://netflix.com/tv2?nftoken={token}", "danger"))
    buttons.append(cb_button(f"{_plain_label('code')} TV code", f"tv:start:{row.get('id')}", "primary"))
    return button_row(*buttons) if buttons else None


def account_picker_blocks(
    rows: list[dict[str, Any]], page: int, total: int, per_page: int = 8, title: str = "Pick an account"
) -> list[Any]:
    if not AVAILABLE:
        return []
    from .formatting import STATUS_ICON

    start = page * per_page
    blocks: list[Any] = [
        head(icon("target"), f" {title}", size=2),
        para(f"page {page + 1} of {max(1, -(-total // per_page))} · {total} saved"),
    ]
    for offset, row in enumerate(rows):
        number = start + offset + 1
        badge = STATUS_ICON.get(row.get("status"), "•")
        who = row.get("email") or row.get("label") or f"account {row.get('id')}"
        bits: list[Any] = [f"{badge} {number}. {who}"]
        if row.get("plan"):
            bits.append(f" · {row['plan']}")
        if row.get("country"):
            bits.append(f" · {row['country']}")
        blocks.append(para(*bits))
    return blocks


def proxy_blocks(stats: dict[str, Any]) -> list[Any]:
    if not AVAILABLE:
        return []
    from .formatting import human_ts

    if not stats.get("enabled"):
        return [
            head(icon("shield"), " Proxies", size=2),
            para("Rotation is off — every check goes out on your own IP."),
        ]
        
    schemes = ", ".join(f"{k} {v}" for k, v in sorted((stats.get("by_scheme") or {}).items())) or "none"
    
    # Wrap sources in a nice formatted list with clickable GitHub links
    source_lines = []
    for src_name, count in sorted((stats.get("by_source") or {}).items()):
        url = SOURCE_URLS.get(src_name)
        if url:
            # Use <a> tag for rich messages (works in blockquotes)
            source_lines.append(f"• {src_name} ({count}) — <a href='{url}'>{url.replace('https://github.com/', '')}</a>")
        else:
            source_lines.append(f"• {src_name} ({count})")
    sources_text = "\n".join(source_lines) or "none"

    blocks = [
        head(icon("bolt"), " Rotating proxies", size=2),
        para(
            icon("alive"), f" alive {stats.get('alive', 0)}   ",
            icon("list"), f" candidates {stats.get('candidates', 0)}",
        ),
        para(icon("globe"), f"  {schemes}"),
        # Wrap the sources in a blockquote for better visual separation
        quote(
            icon("download"), "  sources:\n", sources_text,
            credit="github repos"
        ),
        para(icon("refresh"), f"  last refresh {human_ts(stats.get('last_validate'))}"),
    ]
    if stats.get("alive", 0) == 0:
        blocks.append(
            quote(icon("warn"), "  pool empty — checks fall back to a direct connection")
        )
    return blocks


def tv_code_blocks(code: str = "", account: str = "") -> list[Any]:
    if not AVAILABLE:
        return []
    blocks: list[Any] = [
        head(icon("tv"), " TV sign-in", size=2),
        para("Open the sign-in screen on your TV, then type the code it shows."),
    ]
    if account:
        blocks.append(para(icon("user"), f"  account: {account}"))
    if code:
        blocks.append(para(icon("code"), "  code: ", _code(code)))
    blocks.append(
        quote(icon("info"), "  the TV code expires in a few minutes — send it as soon as it appears")
    )
    return blocks


def tv_result_blocks(ok: bool, reason: str, account: str = "", code: str = "") -> list[Any]:
    if not AVAILABLE:
        return []
    key = "alive" if ok else "dead"
    blocks = [
        head(icon("tv"), " TV sign-in", size=2),
        para(icon(key), f"  {'approved' if ok else 'not confirmed'}"),
    ]
    if account:
        blocks.append(para(icon("user"), f"  account: {account}"))
    if code:
        blocks.append(para(icon("code"), "  code: ", _code(code)))
    if reason:
        blocks.append(quote(reason))
    if not ok:
        blocks.append(
            para(icon("info"), "  if the code is still on screen, try again — codes expire fast")
        )
    return blocks
