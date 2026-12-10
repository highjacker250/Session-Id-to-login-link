"""Netflix / Spotify / Multi-platform cookie tool-bot."""
from __future__ import annotations
import asyncio, io, logging, os, time, zipfile, subprocess, shutil, threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from typing import Any, Optional
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BufferedInputFile, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
import aiohttp
from dotenv import load_dotenv
from core import exporter, formatting, rich, emoji as premium
from core.browser import BrowserVerifier
from core.checker import Checker, parse_proxy_line
from core.cookies import parse_cookie_text, dedupe_bundles
from core.models import Bundle, CheckResult
from core.proxies import ProxyPool, providers_from_env, static_from_env
from core.store import Store, bundle_from_row
from core.tvlogin import normalize_code, pair_best

load_dotenv()

# ─── Config ───
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x.strip().lstrip("-").isdigit()}
CONCURRENCY = int(os.getenv("CONCURRENCY", "15"))
TIMEOUT = int(os.getenv("REQUEST_TIMEOUT", "25"))
GENERATE_NFTOKEN = os.getenv("NFTOKEN", "yes").lower() in ("1", "yes", "true", "on")
NFTOKEN_FOR_FREE = os.getenv("NFTOKEN_FOR_FREE", "no").lower() in ("1", "yes", "true", "on")
BROWSER_MODE = os.getenv("BROWSER", "obscura").strip().lower()
OBSCURA_CDP = os.getenv("OBSCURA_CDP", "http://127.0.0.1:9222").strip()
BROWSER_VERIFY = os.getenv("BROWSER_VERIFY", "alive").strip().lower()
PROXY_FILE = os.getenv("PROXY_FILE", "proxies.txt").strip()
PROXY_MODE = os.getenv("PROXY_MODE", "rotate").strip().lower()
TRUST_ENV = os.getenv("TRUST_ENV", "yes").lower() in ("1", "yes", "true", "on")
DB_PATH = os.getenv("DB_PATH", "data/bot.db").strip()
MAX_BUNDLES = int(os.getenv("MAX_BUNDLES", "300"))
MAX_FILE_BYTES = int(os.getenv("MAX_FILE_BYTES", str(5 * 1024 * 1024)))

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("cookie-bot")
store = Store(DB_PATH)
browser = BrowserVerifier(mode=BROWSER_MODE, cdp_url=OBSCURA_CDP)
LAST_RESULTS: dict[int, list[CheckResult]] = {}
LAST_ROWS: dict[int, list[dict[str, Any]]] = {}
PENDING_TV: dict[int, str] = {}
OBSCURA_PROCESS = None

def start_obscura():
    global OBSCURA_PROCESS
    if BROWSER_MODE != "obscura" or shutil.which("obscura") is None: return
    try:
        OBSCURA_PROCESS = subprocess.Popen(["obscura", "serve", "--port", "9222", "--host", "127.0.0.1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        log.info("[obscura] started on 127.0.0.1:9222")
    except Exception as exc: log.error(f"[obscura] failed: {exc}")

class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path in ("/", "/health"):
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(b'{"ok":true,"status":"running"}')
        else: self.send_response(404); self.end_headers()
    def log_message(self, *args): pass

def start_health_server():
    try: HTTPServer(("0.0.0.0", int(os.getenv("PORT", "8080"))), HealthHandler).serve_forever()
    except Exception: pass

async def self_ping_loop():
    url = os.getenv("RENDER_EXTERNAL_URL", "").strip()
    if not url: return
    await asyncio.sleep(30)
    while True:
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as s:
                async with s.get(f"{url.rstrip('/')}/health"): pass
        except Exception: pass
        await asyncio.sleep(300)

# ─── Premium Button Helper ───
def styled_button(text: str, callback_data: str = "", style: str = None, emoji_key: str = None, url: str = None) -> InlineKeyboardButton:
    kwargs = {"url": url} if url else {"callback_data": callback_data}
    api_kwargs = {}
    if style: api_kwargs["style"] = style
    if emoji_key:
        eid = premium.emoji_id(emoji_key)
        if eid: api_kwargs["icon_custom_emoji_id"] = eid
    if api_kwargs: kwargs["api_kwargs"] = api_kwargs
    try: return InlineKeyboardButton(text, **kwargs)
    except TypeError:
        kwargs.pop("api_kwargs", None)
        return InlineKeyboardButton(text, **kwargs)

def main_menu() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(styled_button("Import cookies", "menu:import", "primary", "import"), styled_button("Accounts", "menu:accounts", "primary", "user"))
    builder.row(styled_button("TV login", "menu:tv", "primary", "tv"), styled_button("NFToken", "menu:nftoken", "success", "link"))
    builder.row(styled_button("Filter & search", "menu:filter", "primary", "filter"), styled_button("Proxies", "menu:proxies", "danger", "bolt"))
    builder.row(styled_button("Stats", "menu:stats", "primary", "stats"), styled_button("Export", "menu:export", "success", "export"))
    builder.row(styled_button("Help", "menu:help", "primary", "info"))
    return builder.as_markup()

def result_keyboard(result: CheckResult, index: int) -> Optional[InlineKeyboardMarkup]:
    builder = InlineKeyboardBuilder()
    added = False
    for label, url in result.nftoken_links():
        builder.row(styled_button(label, "", "primary", "link", url=url))
        added = True
    if result.family_invite:
        builder.row(styled_button("Family invite", "", "success", "user", url=result.family_invite))
        added = True
    builder.row(styled_button("Export cookies", f"res:exp:{index}", "primary", "download"), styled_button("Recheck", f"res:chk:{index}", "success", "refresh"))
    if browser.enabled: builder.row(styled_button("Browser verify", f"res:web:{index}", "primary", "shield"))
    return builder.as_markup() if added or browser.enabled else builder.as_markup()

def filter_menu() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="Netflix", callback_data="flt:svc:netflix"); builder.button(text="Spotify", callback_data="flt:svc:spotify")
    builder.button(text="Alive", callback_data="flt:st:ALIVE"); builder.button(text="Free", callback_data="flt:st:FREE")
    builder.button(text="Dead", callback_data="flt:st:DEAD"); builder.button(text="Has NFToken", callback_data="flt:nt:1")
    builder.button(text="Subscribed", callback_data="flt:sub:1"); builder.button(text="Premium", callback_data="flt:plan:premium")
    builder.button(text="Expiring ≤7d", callback_data="flt:exp:7"); builder.button(text="Expired", callback_data="flt:expired:1")
    builder.button(text="Text search", callback_data="flt:search"); builder.button(text="Reset", callback_data="flt:reset")
    builder.adjust(2, 3, 3, 2)
    return builder.as_markup()

def export_menu() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="Full details (.txt)", callback_data="exp:full"); builder.button(text="Cookies only (.txt)", callback_data="exp:cookies")
    builder.button(text="Login links (.txt)", callback_data="exp:links"); builder.button(text="JSON", callback_data="exp:json")
    builder.button(text="CSV", callback_data="exp:csv"); builder.button(text="Netscape files (.zip)", callback_data="exp:zip")
    builder.adjust(2, 2, 2)
    return builder.as_markup()

class Flow(StatesGroup):
    cookie_text = State(); nftoken_text = State(); search_text = State(); tv_code = State()

async def guard(message: Message) -> bool:
    if not ADMIN_IDS or message.from_user.id in ADMIN_IDS: return True
    await message.answer("🔒 Private bot.")
    return False

def extract_text_files(raw: bytes, filename: str) -> list[tuple[str, str]]:
    if (filename or "").lower().endswith(".zip"):
        out = []
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                for info in archive.infolist():
                    if info.is_dir() or info.file_size > MAX_FILE_BYTES: continue
                    try: text = archive.read(info).decode("utf-8", errors="ignore")
                    except Exception: continue
                    if text.strip(): out.append((os.path.basename(info.filename), text))
        except zipfile.BadZipFile: return []
        return out
    text = raw.decode("utf-8", errors="ignore")
    return [(os.path.basename(filename or "pasted"), text)] if text.strip() else []

def clip(text: str, limit: int = 3900) -> str:
    return text if len(text) <= limit else text[: limit - 30] + "\n<i>…truncated</i>"

async def send_card(message: Message, blocks: list[Any], fallback_html: str, reply_markup: Any = None) -> None:
    await rich.send_rich(message.bot, message.chat.id, blocks, reply_markup=reply_markup, fallback_html=fallback_html)

async def pool_ready() -> None:
    try: await PROXY_POOL.ensure()
    except Exception as exc: log.warning("proxy pool refresh failed: %s", exc)

def checker_for(concurrency: int = None, nftoken: bool = None, free_tokens: bool = None) -> Checker:
    return Checker(
        concurrency=concurrency or CONCURRENCY, timeout=TIMEOUT, proxies=PROXIES,
        generate_nftoken=GENERATE_NFTOKEN if nftoken is None else nftoken,
        nftoken_for_free=NFTOKEN_FOR_FREE if free_tokens is None else free_tokens,
        browser=browser, browser_verify=BROWSER_VERIFY, trust_env=TRUST_ENV, proxy_pool=PROXY_POOL,
    )

async def run_check(message: Message, bundles: list[Bundle]) -> None:
    if not bundles:
        await message.answer("❌ Nothing parsed.")
        return
    original_count = len(bundles)
    bundles = dedupe_bundles(bundles)
    if len(bundles) < original_count: await message.answer(f"🔍 Removed {original_count - len(bundles)} duplicate cookie(s).")
    if not bundles: return
    if len(bundles) > MAX_BUNDLES: bundles = bundles[:MAX_BUNDLES]
    started = time.monotonic()
    status_msg = await message.answer(f"⏳ Checking <b>{len(bundles)}</b> cookie set(s)...")
    async def on_progress(done: int, total: int) -> None:
        try: await status_msg.edit_text(formatting.progress(done, total))
        except Exception: pass
    await pool_ready()
    checker = checker_for()
    results = await checker.run(bundles, progress=on_progress)
    elapsed = time.monotonic() - started
    user_id = message.from_user.id
    LAST_RESULTS[user_id] = results
    label = bundles[0].label or f"batch-{int(time.time())}"
    batch_id = await store.create_batch(user_id, label, len(results))
    await store.save_results(batch_id, user_id, results)
    try: await status_msg.edit_text(formatting.summary(results, elapsed))
    except Exception: pass
    await send_card(message, rich.summary_blocks(results, elapsed), formatting.summary(results, elapsed))
    shown = 0
    for index, result in enumerate(results):
        if result.status not in ("ALIVE", "FREE"): continue
        if shown >= 5: break
        markup = result_keyboard(result, index)
        await send_card(message, rich.account_blocks(result, index + 1), clip(formatting.card(result, index + 1)), reply_markup=markup)
        shown += 1
    alive = [r for r in results if r.status in ("ALIVE", "FREE")]
    if alive:
        txt = exporter.build_txt(alive, mode="full")
        await message.answer_document(BufferedInputFile(txt.encode(), filename=f"hits.txt"), caption=f"📄 {len(alive)} live session(s)")
        netscape = exporter.build_netscape_zip(alive)
        if netscape: await message.answer_document(BufferedInputFile(netscape, filename=f"netscape.zip"), caption="📦 Netscape files")
        await message.answer("More options:", reply_markup=export_menu())

router = Router()

@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    if not await guard(message): return
    await state.clear()
    c_icon = premium.tg_emoji("cookie"); import_icon = premium.tg_emoji("import")
    text = (
        f"{c_icon} <b>Cookie tool-bot</b>\n\n"
        f"Send me cookies in any of these forms:\n"
        f"• raw header — <code>NetflixId=…; sessionid=…</code>\n"
        f"• Netscape <code>cookies.txt</code>\n"
        f"• JSON from Cookie-Editor / EditThisCookie\n"
        f"• a <code>.zip</code> full of per-account files\n\n"
        "I check them, pull the plan / country / profiles, then build one-click "
        "<b>NFToken</b> login links, session ids and clean exports.\n\n"
        "Saved accounts live in <b>/accounts</b> — pick one, tap a login link, or approve a "
        "<b>TV code</b> with it.\n\n"
        f"⚙️ concurrency {CONCURRENCY} · NFToken {'on' if GENERATE_NFTOKEN else 'off'} · "
        f"browser {BROWSER_MODE} · proxies {PROXY_MODE}\n"
        f"🆔 your id: <code>{message.from_user.id}</code>"
    )
    await message.answer(text, reply_markup=main_menu())

@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    if not await guard(message): return
    await message.answer(
        "<b>Commands</b>\n"
        "/start — menu\n/check — paste cookies to check\n/accounts — pick a saved account\n"
        "/tvlogin — approve a TV code\n/nftoken — NFToken only\n/filter — search saved sessions\n"
        "/export — export saved sessions\n/proxies — proxy pool status\n/stats — totals\n"
        "/purge — delete all your saved data\n/id — your telegram id",
        reply_markup=main_menu(),
    )

@router.message(Command("id"))
async def cmd_id(message: Message) -> None:
    await message.answer(f"<code>{message.from_user.id}</code>")

@router.message(Command("check"))
async def cmd_check(message: Message, state: FSMContext) -> None:
    if not await guard(message): return
    await state.set_state(Flow.cookie_text)
    await message.answer("📥 Paste cookies or send a .txt / .json / .zip file.")

@router.message(Command("nftoken"))
async def cmd_nftoken(message: Message, state: FSMContext) -> None:
    if not await guard(message): return
    await state.set_state(Flow.nftoken_text)
    await message.answer("🎟 Paste a Netflix cookie — I'll return the login links only.")

@router.message(Command("filter"))
async def cmd_filter(message: Message, state: FSMContext) -> None:
    if not await guard(message): return
    await state.clear()
    await message.answer("🔎 Filter saved sessions:", reply_markup=filter_menu())

@router.message(Command("export"))
async def cmd_export(message: Message) -> None:
    if not await guard(message): return
    await message.answer("📤 Choose a format:", reply_markup=export_menu())

@router.message(Command("stats"))
async def cmd_stats(message: Message) -> None:
    if not await guard(message): return
    await send_stats(message)

async def send_stats(message: Message) -> None:
    data = await store.stats(message.from_user.id)
    by_status = data["by_status"]
    await message.answer(
        "📊 <b>Your data</b>\n"
        f"accounts stored: <b>{data['total']}</b>\n"
        f"batches: <b>{data['batches']}</b>\n"
        f"✅ alive: <b>{by_status.get('ALIVE', 0)}</b>\n"
        f"🟡 free: <b>{by_status.get('FREE', 0)}</b>\n"
        f"❌ dead: <b>{by_status.get('DEAD', 0)}</b>\n"
        f"⚠️ error: <b>{by_status.get('ERROR', 0)}</b>",
        reply_markup=main_menu(),
    )

@router.message(Command("purge"))
async def cmd_purge(message: Message) -> None:
    if not await guard(message): return
    await store.purge_user(message.from_user.id)
    LAST_RESULTS.pop(message.from_user.id, None)
    LAST_ROWS.pop(message.from_user.id, None)
    await message.answer("🧹 Deleted everything stored for your account.")

@router.message(Flow.cookie_text, F.text)
@router.message(Flow.nftoken_text, F.text)
async def on_cookie_text(message: Message, state: FSMContext) -> None:
    current = await state.get_state()
    await state.clear()
    bundles = parse_cookie_text(message.text, source="paste")
    if current == Flow.nftoken_text.state:
        await nftoken_only(message, bundles)
        return
    await run_check(message, bundles)

@router.message(F.document)
async def on_document(message: Message, state: FSMContext) -> None:
    if not await guard(message): return
    await state.clear()
    document = message.document
    if document.file_size and document.file_size > MAX_FILE_BYTES * 4:
        await message.answer("⚠️ File too large (limit ~20MB).")
        return
    file = await message.bot.get_file(document.file_id)
    buffer = io.BytesIO()
    await message.bot.download_file(file.file_path, destination=buffer)
    raw = buffer.getvalue()
    blocks = extract_text_files(raw, document.file_name or "upload")
    if not blocks:
        await message.answer("❌ Couldn't read that file.")
        return
    bundles: list[Bundle] = []
    for label, text in blocks: bundles.extend(parse_cookie_text(text, source="file", label=label))
    original_count = len(bundles)
    bundles = dedupe_bundles(bundles)
    if len(bundles) < original_count: await message.answer(f"🔍 Removed {original_count - len(bundles)} duplicate cookie file(s).")
    await run_check(message, bundles)

async def nftoken_only(message: Message, bundles: list[Bundle]) -> None:
    if not bundles:
        await message.answer("❌ No cookie parsed.")
        return
    bundles = dedupe_bundles(bundles)
    await pool_ready()
    checker = checker_for(nftoken=True, free_tokens=True)
    results = await checker.run(bundles[:50])
    LAST_RESULTS[message.from_user.id] = results
    sent = 0
    for index, result in enumerate(results):
        if result.nftoken:
            await message.answer(clip(formatting.card(result, index + 1)), reply_markup=result_keyboard(result, index), disable_web_page_preview=True)
            sent += 1
        elif result.status == "DEAD": await message.answer(f"❌ #{index + 1} dead — {formatting.esc(result.reason)}")
        else: await message.answer(f"⚠️ #{index + 1} no token ({formatting.esc(result.reason or result.status)})")
    if sent: await message.answer("👆 Tap a device button to log straight in.")

@router.callback_query(F.data.startswith("menu:"))
async def on_menu(callback: CallbackQuery, state: FSMContext) -> None:
    action = callback.data.split(":", 1)[1]
    await callback.answer()
    if action == "import":
        await state.set_state(Flow.cookie_text)
        await callback.message.answer("📥 Paste cookies or send a .txt / .json / .zip file.")
    elif action == "accounts":
        await state.clear()
        await send_picker(callback.message, callback.from_user.id)
    elif action == "tv":
        await state.set_state(Flow.tv_code)
        await state.update_data(account_id=None)
        await send_card(callback.message, rich.tv_code_blocks(), "📺 <b>TV sign-in</b>\nSend the code shown on your TV.")
    elif action == "proxies": await send_proxies(callback.message)
    elif action == "nftoken":
        await state.set_state(Flow.nftoken_text)
        await callback.message.answer("🎟 Paste a Netflix cookie — login links only.")
    elif action == "filter":
        await state.clear()
        await callback.message.answer("🔎 Filter saved sessions:", reply_markup=filter_menu())
    elif action == "stats": await send_stats(callback.message)
    elif action == "export": await callback.message.answer("📤 Choose a format:", reply_markup=export_menu())
    elif action == "help": await cmd_help(callback.message)

@router.callback_query(F.data.startswith("res:"))
async def on_result(callback: CallbackQuery) -> None:
    _, action, index_raw = callback.data.split(":")
    index = int(index_raw)
    results = LAST_RESULTS.get(callback.from_user.id, [])
    if index >= len(results): return await callback.answer("Expired.", show_alert=True)
    result = results[index]
    await callback.answer()
    if action == "exp":
        if not result.bundle: return await callback.message.answer("No cookies on this entry.")
        name = formatting.esc(result.bundle.label or result.email or f"account-{index + 1}")
        await callback.message.answer_document(BufferedInputFile(result.bundle.to_netscape().encode(), filename=f"{index + 1}.txt"), caption=f"🍪 Netscape — {name}")
        await callback.message.answer_document(BufferedInputFile(result.bundle.to_json().encode(), filename=f"{index + 1}.json"), caption="🧾 JSON — import into Cookie-Editor")
    elif action == "chk":
        if not result.bundle: return
        await callback.message.answer("🔄 Rechecking…")
        await pool_ready()
        checker = checker_for(concurrency=1)
        fresh = (await checker.run([result.bundle]))[0]
        results[index] = fresh
        await send_card(callback.message, rich.account_blocks(fresh, index + 1), clip(formatting.card(fresh, index + 1)), reply_markup=result_keyboard(fresh, index))
    elif action == "web":
        if not browser.enabled: return await callback.message.answer("Browser verify disabled.")
        if not result.bundle: return
        wait = await callback.message.answer("🌐 Opening in headless browser…")
        data = await browser.verify(result.bundle, result.service)
        if data.get("error"): return await wait.edit_text(f"⚠️ Browser error: <code>{formatting.esc(data['error'])}</code>")
        verdict = "✅ logged in" if data.get("logged_in") else "❌ not logged in"
        await wait.edit_text(f"{verdict}\n🔗 <code>{formatting.esc(data.get('url'))}</code>\n📄 {formatting.esc(data.get('title'))}")
        if data.get("screenshot"): await callback.message.answer_photo(BufferedInputFile(data["screenshot"], filename="verify.png"))

@router.callback_query(F.data.startswith("flt:"))
async def on_filter(callback: CallbackQuery, state: FSMContext) -> None:
    parts = callback.data.split(":")
    action = parts[1]
    await callback.answer()
    if action == "search":
        await state.set_state(Flow.search_text)
        return await callback.message.answer("✍️ Send a keyword.")
    if action == "reset":
        LAST_ROWS.pop(callback.from_user.id, None)
        return await callback.message.answer("♻️ Filter reset.", reply_markup=filter_menu())
    filters = {}
    if action == "svc": filters["service"] = parts[2]
    elif action == "st": filters["status"] = parts[2]
    elif action == "plan": filters["plan"] = parts[2]
    elif action == "nt": filters["has_nftoken"] = True
    elif action == "exp": filters["expiring_days"] = int(parts[2])
    elif action == "expired": filters["expired"] = True
    elif action == "sub": filters["subscribed"] = True
    elif action == "country": filters["country"] = parts[2]
    rows = await store.search(callback.from_user.id, limit=20, **filters)
    LAST_ROWS[callback.from_user.id] = rows
    if not rows: return await callback.message.answer("Nothing matched.")
    for row in rows[:10]: await callback.message.answer(clip(formatting.row_card(row)))
    await callback.message.answer(f"Found <b>{len(rows)}</b>.", reply_markup=export_menu())

@router.message(Flow.search_text)
async def on_search_text(message: Message, state: FSMContext) -> None:
    await state.clear()
    rows = await store.search(message.from_user.id, text=message.text.strip(), limit=20)
    LAST_ROWS[message.from_user.id] = rows
    if not rows: return await message.answer("Nothing matched.")
    for row in rows[:10]: await message.answer(clip(formatting.row_card(row)))
    await message.answer(f"Found <b>{len(rows)}</b>.", reply_markup=export_menu())

@router.callback_query(F.data.startswith("exp:"))
async def on_export(callback: CallbackQuery) -> None:
    mode = callback.data.split(":", 1)[1]
    await callback.answer()
    results = LAST_RESULTS.get(callback.from_user.id) or []
    rows = LAST_ROWS.get(callback.from_user.id) or []
    if not results and not rows: rows = await store.search(callback.from_user.id, limit=500)
    if not results and rows: results = exporter.rows_to_results(rows)
    if not results: return await callback.message.answer("Nothing to export yet.")
    stamp = int(time.time())
    if mode == "full":
        payload = exporter.build_txt(results, mode="full")
        await callback.message.answer_document(BufferedInputFile(payload.encode(), filename=f"full-{stamp}.txt"), caption=f"📄 {len(results)} entries")
    elif mode == "cookies":
        payload = exporter.build_txt(results, mode="cookies")
        await callback.message.answer_document(BufferedInputFile(payload.encode(), filename=f"cookies-{stamp}.txt"), caption="🍪 headers")
    elif mode == "links":
        payload = exporter.build_txt(results, mode="links")
        await callback.message.answer_document(BufferedInputFile(payload.encode(), filename=f"links-{stamp}.txt"), caption="🔗 links")
    elif mode == "json":
        payload = exporter.build_json(results)
        await callback.message.answer_document(BufferedInputFile(payload.encode(), filename=f"accounts-{stamp}.json"))
    elif mode == "csv":
        payload = exporter.build_csv(results)
        await callback.message.answer_document(BufferedInputFile(payload.encode(), filename=f"accounts-{stamp}.csv"))
    elif mode == "zip":
        payload = exporter.build_netscape_zip(results)
        if not payload: return await callback.message.answer("No live sessions.")
        await callback.message.answer_document(BufferedInputFile(payload, filename=f"netscape-{stamp}.zip"), caption="📦 Netscape")

PER_PAGE = int(os.getenv("PICKER_PAGE", "8"))
STATUS_BADGE = {"ALIVE": "✅", "FREE": "🟡", "DEAD": "❌", "ERROR": "⚠️"}

def picker_keyboard(rows, page, total, per_page=PER_PAGE, prefix="acc:pick", nav="acc:pg"):
    builder = InlineKeyboardBuilder()
    for row in rows:
        badge = STATUS_BADGE.get(row.get("status"), "•")
        who = row.get("email") or row.get("label") or f"#{row.get('id')}"
        builder.row(InlineKeyboardButton(text=f"{badge} {str(who)[:32]}", callback_data=f"{prefix}:{row.get('id')}"))
    pages = max(1, -(-total // per_page))
    nav_row = []
    if page > 0: nav_row.append(InlineKeyboardButton(text="◀", callback_data=f"{nav}:{page - 1}"))
    nav_row.append(InlineKeyboardButton(text=f"{page + 1}/{pages}", callback_data="noop"))
    if (page + 1) * per_page < total: nav_row.append(InlineKeyboardButton(text="▶", callback_data=f"{nav}:{page + 1}"))
    builder.row(*nav_row)
    return builder.as_markup()

def account_keyboard(row, page=0):
    builder = InlineKeyboardBuilder()
    token = row.get("nftoken")
    if token:
        builder.row(styled_button("PC login", "", "primary", "pc", url=f"https://netflix.com/?nftoken={token}"))
        builder.row(styled_button("Phone login", "", "success", "phone", url=f"https://netflix.com/unsupported?nftoken={token}"), styled_button("TV login", "", "danger", "tv", url=f"https://netflix.com/tv2?nftoken={token}"))
    else: builder.row(styled_button("Generate login link", f"acc:token:{row.get('id')}", "primary", "link"))
    builder.row(styled_button("TV code login", f"tv:start:{row.get('id')}", "primary", "code"), styled_button("Cookies", f"acc:cookies:{row.get('id')}", "success", "cookie"))
    builder.row(styled_button("Recheck", f"acc:chk:{row.get('id')}", "primary", "refresh"), styled_button("Back", f"acc:pg:{page}", "danger", "back"))
    return builder.as_markup()

async def send_picker(message, user_id, page=0, title="Pick an account", prefix="acc:pick", nav="acc:pg", **filters):
    rows, total = await store.page_accounts(user_id, page=page, per_page=PER_PAGE, **filters)
    if not total: return await message.answer("No saved accounts match yet.", reply_markup=main_menu())
    listing = "\n".join(f"{STATUS_BADGE.get(r.get('status'), '•')} {formatting.esc(r.get('email') or r.get('label') or r.get('id'))}" for r in rows)
    await send_card(message, rich.account_picker_blocks(rows, page, total, PER_PAGE, title), f"<b>{formatting.esc(title)}</b>\n{listing}", reply_markup=picker_keyboard(rows, page, total, prefix=prefix, nav=nav))

async def open_account(message, user_id, account_id, page=0):
    row = await store.get(user_id, account_id)
    if not row: return await message.answer("Account gone — open /accounts.")
    blocks = rich.account_row_blocks(row)
    rich_row = rich.account_row_buttons(row, bool(row.get("nftoken")))
    if rich_row: blocks.append(rich_row)
    await send_card(message, blocks, formatting.row_card(row), reply_markup=None if rich_row else account_keyboard(row, page))

@router.callback_query(F.data == "noop")
async def on_noop(callback: CallbackQuery) -> None: await callback.answer()
@router.callback_query(F.data.startswith("acc:pg:"))
async def on_acc_page(callback: CallbackQuery) -> None:
    await callback.answer()
    await send_picker(callback.message, callback.from_user.id, page=int(callback.data.split(":")[2]))
@router.callback_query(F.data.startswith("acc:pick:"))
async def on_acc_pick(callback: CallbackQuery) -> None:
    await callback.answer()
    await open_account(callback.message, callback.from_user.id, int(callback.data.split(":")[2]))

@router.callback_query(F.data.startswith("acc:cookies:"))
async def on_acc_cookies(callback: CallbackQuery) -> None:
    account_id = int(callback.data.split(":")[2])
    row = await store.get(callback.from_user.id, account_id)
    await callback.answer()
    if not row: return await callback.message.answer("Not found.")
    bundle = bundle_from_row(row)
    await callback.message.answer_document(BufferedInputFile(bundle.to_netscape().encode(), filename=f"{account_id}.txt"), caption="🍪 Netscape")
    await callback.message.answer_document(BufferedInputFile(bundle.to_json().encode(), filename=f"{account_id}.json"), caption="🧾 JSON")

@router.callback_query(F.data.startswith("acc:token:"))
async def on_acc_token(callback: CallbackQuery) -> None:
    account_id = int(callback.data.split(":")[2])
    row = await store.get(callback.from_user.id, account_id)
    await callback.answer()
    if not row: return await callback.message.answer("Not found.")
    bundle = bundle_from_row(row)
    if not bundle.cookies: return await callback.message.answer("No cookies.")
    wait = await callback.message.answer("⚡ Generating token...")
    await pool_ready()
    checker = checker_for(concurrency=1, nftoken=True, free_tokens=True)
    result = (await checker.run([bundle]))[0]
    if result.nftoken:
        await store.update_fields(callback.from_user.id, account_id, nftoken=result.nftoken, nftoken_expires=result.nftoken_expires, status=result.status, reason=result.reason)
        fresh = await store.get(callback.from_user.id, account_id)
        try: await wait.delete()
        except Exception: pass
        await send_card(callback.message, rich.account_row_blocks(fresh or row), formatting.card(result, 1), reply_markup=account_keyboard(fresh or row))
        return
    await wait.edit_text(f"⚠️ Couldn't create token — {formatting.esc(result.reason or result.status)}")

@router.callback_query(F.data.startswith("acc:chk:"))
async def on_acc_check(callback: CallbackQuery) -> None:
    account_id = int(callback.data.split(":")[2])
    row = await store.get(callback.from_user.id, account_id)
    await callback.answer()
    if not row: return await callback.message.answer("Not found.")
    bundle = bundle_from_row(row)
    wait = await callback.message.answer("🔄 Rechecking…")
    await pool_ready()
    checker = checker_for(concurrency=1)
    fresh = (await checker.run([bundle]))[0]
    await store.update_fields(callback.from_user.id, account_id, status=fresh.status, reason=fresh.reason, email=fresh.email or row.get("email"), plan=fresh.plan, country=fresh.country, profiles=fresh.profiles, next_billing=fresh.next_billing, member_since=fresh.member_since, max_streams=fresh.max_streams, quality=fresh.quality, price=fresh.price, payment=fresh.payment, hold=fresh.hold, nftoken=fresh.nftoken or row.get("nftoken"), nftoken_expires=fresh.nftoken_expires or row.get("nftoken_expires"), checked_at=int(time.time()))
    updated = await store.get(callback.from_user.id, account_id) or row
    try: await wait.delete()
    except Exception: pass
    markup = rich.account_row_buttons(updated, bool(updated.get("nftoken")))
    await send_card(callback.message, rich.account_row_blocks(updated), formatting.card(fresh, 1), reply_markup=None if markup else account_keyboard(updated))

async def run_tv_pair(message: Message, user_id: int, account_id: int, code: str) -> None:
    clean = normalize_code(code)
    if not clean: return await message.answer("❌ Invalid TV code.")
    row = await store.get(user_id, account_id)
    if not row: return await message.answer("Not found.")
    bundle = bundle_from_row(row)
    if not bundle.cookies: return await message.answer("No cookies.")
    who = formatting.esc(row.get("email") or row.get("label") or f"#{account_id}")
    wait = await message.answer(f"📺 Approving <code>{formatting.esc(clean)}</code> on {who}…")
    await pool_ready()
    proxy = PROXY_POOL.pick()
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT + 20), trust_env=TRUST_ENV) as session:
            outcome = await pair_best(session, bundle, clean, timeout=TIMEOUT, proxy=proxy, browser=browser)
    except Exception as exc:
        outcome = None; reason = f"{type(exc).__name__}"
    finally: PROXY_POOL.release(proxy)
    if outcome is None:
        try: await wait.edit_text(f"⚠️ TV sign-in failed — {formatting.esc(reason)}")
        except Exception: pass
        return
    if proxy: PROXY_POOL.report(proxy, outcome.ok)
    try: await wait.delete()
    except Exception: pass
    fallback = f"{'✅' if outcome.ok else '⚠️'} {formatting.esc(outcome.reason or outcome.status)}\naccount {who} · code <code>{formatting.esc(clean)}</code>"
    if not outcome.ok and not browser.enabled: outcome.reason = f"{outcome.reason or 'unconfirmed'} · needs browser backend"
    await send_card(message, rich.tv_result_blocks(outcome.ok, outcome.reason, who, clean), fallback)
    if outcome.screenshot:
        try: await message.answer_photo(BufferedInputFile(outcome.screenshot, filename="tv.png"), caption="📺 what Netflix showed")
        except Exception: pass

@router.message(Command("tvlogin"))
async def cmd_tvlogin(message: Message, state: FSMContext) -> None:
    if not await guard(message): return
    await state.set_state(Flow.tv_code)
    await state.update_data(account_id=None)
    await send_card(message, rich.tv_code_blocks(), "📺 <b>TV sign-in</b>\nSend the code shown on your TV.")

@router.callback_query(F.data.startswith("tv:start:"))
async def on_tv_start(callback: CallbackQuery, state: FSMContext) -> None:
    account_id = int(callback.data.split(":")[2])
    row = await store.get(callback.from_user.id, account_id)
    await callback.answer()
    if not row: return await callback.message.answer("Not found.")
    who = row.get("email") or row.get("label") or f"#{account_id}"
    await state.set_state(Flow.tv_code)
    await state.update_data(account_id=account_id)
    await send_card(callback.message, rich.tv_code_blocks(account=who), f"📺 <b>TV sign-in</b> — account <code>{formatting.esc(who)}</code>\nSend the code shown on your TV.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[styled_button("Cancel", "tv:cancel", "danger", "x")]]))

@router.callback_query(F.data == "tv:cancel")
async def on_tv_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer("Cancelled")
    await callback.message.answer("TV sign-in cancelled.", reply_markup=main_menu())

@router.message(Flow.tv_code, F.text)
async def on_tv_code(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    account_id = data.get("account_id")
    code_raw = (message.text or "").strip()
    if code_raw.startswith("/"):
        await state.clear()
        return await fallback(message)
    clean = normalize_code(code_raw)
    if not clean: return await message.answer("❌ Invalid code. Send 4-12 letters/digits.")
    if account_id:
        await state.clear()
        return await run_tv_pair(message, message.from_user.id, int(account_id), clean)
    rows, total = await store.page_accounts(message.from_user.id, page=0, per_page=PER_PAGE)
    if not total:
        await state.clear()
        return await message.answer("No accounts saved.", reply_markup=main_menu())
    PENDING_TV[message.from_user.id] = clean
    await state.clear()
    await send_card(message, rich.account_picker_blocks(rows, 0, total, PER_PAGE, f"Approve {clean} with which account?"), f"<b>Code {formatting.esc(clean)}</b> — which account?", reply_markup=picker_keyboard(rows, 0, total, prefix="tvc:pick", nav="tvc:pg"))

@router.callback_query(F.data.startswith("tvc:pg:"))
async def on_tvc_page(callback: CallbackQuery) -> None:
    page = int(callback.data.split(":")[2])
    code = PENDING_TV.get(callback.from_user.id, "")
    await callback.answer()
    rows, total = await store.page_accounts(callback.from_user.id, page=page, per_page=PER_PAGE)
    if not total: return await callback.message.answer("No accounts saved.")
    await send_card(callback.message, rich.account_picker_blocks(rows, page, total, PER_PAGE, f"Approve {code} with which account?"), f"<b>Code {formatting.esc(code)}</b> — which account?", reply_markup=picker_keyboard(rows, page, total, prefix="tvc:pick", nav="tvc:pg"))

@router.callback_query(F.data.startswith("tvc:pick:"))
async def on_tvc_pick(callback: CallbackQuery) -> None:
    account_id = int(callback.data.split(":")[2])
    code = PENDING_TV.pop(callback.from_user.id, "")
    await callback.answer()
    if not code: return await callback.message.answer("Code expired — run /tvlogin again.")
    await run_tv_pair(callback.message, callback.from_user.id, account_id, code)

def proxy_menu() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(styled_button("Refresh & test", "prox:refresh", "primary", "refresh"))
    builder.row(styled_button("Stats", "prox:stats", "primary", "stats"))
    return builder.as_markup()

async def send_proxies(message: Message) -> None:
    stats = PROXY_POOL.stats()
    sources = ", ".join(sorted(stats.get("by_source") or {})) or "none"
    fallback = f"<b>⚡ Proxy pool</b>\nalive {stats['alive']} / candidates {stats['candidates']}\nused {stats['requests']} · failed {stats['failures']}\nsources: {formatting.esc(sources)}"
    await send_card(message, rich.proxy_blocks(stats), fallback, reply_markup=proxy_menu())

@router.message(Command("proxies"))
async def cmd_proxies(message: Message) -> None:
    if not await guard(message): return
    await send_proxies(message)

@router.callback_query(F.data == "prox:stats")
async def on_prox_stats(callback: CallbackQuery) -> None:
    await callback.answer()
    await send_proxies(callback.message)

@router.callback_query(F.data == "prox:refresh")
async def on_prox_refresh(callback: CallbackQuery) -> None:
    await callback.answer("Refreshing…")
    if not PROXY_POOL.enabled: return await callback.message.answer("Proxy rotation is off.")
    wait = await callback.message.answer("⚡ Fetching and testing proxies…")
    result = await PROXY_POOL.refresh(validate=True, limit=PROXY_POOL.max_validate)
    try: await wait.edit_text(f"✅ pool refreshed — {result['alive']} alive of {result['total']} candidates")
    except Exception: pass
    await send_proxies(callback.message)

@router.message()
async def fallback(message: Message) -> None:
    if not await guard(message): return
    if message.text:
        bundles = parse_cookie_text(message.text, source="paste")
        if bundles: return await run_check(message, bundles)
    await message.answer("Send cookies, a file, or use the menu.", reply_markup=main_menu())

async def main() -> None:
    if not BOT_TOKEN: raise SystemExit("BOT_TOKEN missing")
    start_obscura()
    await asyncio.sleep(2)
    threading.Thread(target=start_health_server, daemon=True).start()
    asyncio.create_task(self_ping_loop())
    await store.init()
    if PROXY_POOL.enabled: PROXY_POOL.start()
    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dispatcher = Dispatcher(storage=MemoryStorage())
    dispatcher.include_router(router)
    try:
        await bot.delete_webhook(drop_pending_updates=True)
        await dispatcher.start_polling(bot)
    finally:
        await PROXY_POOL.stop()
        await browser.close()
        await bot.session.close()

if __name__ == "__main__":
    try: asyncio.run(main())
    except (KeyboardInterrupt, SystemExit): pass
