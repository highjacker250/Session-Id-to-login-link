"""Export helpers: txt / json / csv / per-account netscape files (zipped)."""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from typing import Any, Iterable, Optional

from .models import CheckResult
from .store import bundle_from_row

SAFE_RE = re.compile(r"[^A-Za-z0-9._@-]+")


def _safe(name: str, fallback: str = "account") -> str:
    cleaned = SAFE_RE.sub("_", (name or "").strip())[:60].strip("._-")
    return cleaned or fallback


def _row_of(result: CheckResult) -> dict[str, Any]:
    return result.to_row(0, 0, 0)


def build_txt(results: Iterable[CheckResult], mode: str = "full", include_dead: bool = False) -> str:
    """mode: full | cookies | links"""
    blocks: list[str] = []
    index = 0
    for result in results:
        if not include_dead and result.status not in ("ALIVE", "FREE"):
            continue
        index += 1
        bundle = result.bundle
        if mode == "cookies":
            if bundle:
                blocks.append(bundle.header())
            continue
        if mode == "links":
            if result.nftoken:
                blocks.append(f"https://netflix.com/?nftoken={result.nftoken}")
            elif result.family_invite:
                blocks.append(result.family_invite)
            continue

        lines = [f"--- #{index} ---"]
        lines.append(f"service      : {result.service}")
        lines.append(f"status       : {result.status}")
        if result.bundle and result.bundle.label:
            lines.append(f"label        : {result.bundle.label}")
        if result.email:
            lines.append(f"email        : {result.email}")
        if result.country:
            lines.append(f"country      : {result.country}")
        if result.plan:
            lines.append(f"plan         : {result.plan}")
        if result.max_streams:
            lines.append(f"max_streams  : {result.max_streams}")
        if result.quality:
            lines.append(f"quality      : {result.quality}")
        if result.price:
            lines.append(f"price        : {result.price}")
        if result.next_billing:
            lines.append(f"next_billing : {result.next_billing}")
        if result.member_since:
            lines.append(f"member_since : {result.member_since}")
        if result.profiles:
            lines.append(f"profiles     : {result.profiles}")
        if result.user_guid:
            lines.append(f"user_guid    : {result.user_guid}")
        if result.session_id():
            lines.append(f"session_id   : {result.session_id()}")
        if result.nftoken:
            lines.append(f"nftoken      : {result.nftoken}")
            lines.append(f"nftoken_link : https://netflix.com/?nftoken={result.nftoken}")
        if result.family_invite:
            lines.append(f"family_invite: {result.family_invite}")
        if bundle:
            lines.append(f"cookies      : {bundle.header()}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def build_json(results: Iterable[CheckResult], include_dead: bool = False) -> str:
    payload = []
    for result in results:
        if not include_dead and result.status not in ("ALIVE", "FREE"):
            continue
        row = _row_of(result)
        row.pop("user_id", None)
        row.pop("batch_id", None)
        row["cookies"] = result.bundle.cookies_json_obj() if result.bundle else []
        row["nftoken_links"] = [{"label": l, "url": u} for l, u in result.nftoken_links()]
        payload.append(row)
    return json.dumps(payload, indent=2, ensure_ascii=False)


def build_csv(results: Iterable[CheckResult], include_dead: bool = False) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["service", "status", "email", "plan", "country", "profiles", "next_billing", "nftoken", "cookies"]
    )
    for result in results:
        if not include_dead and result.status not in ("ALIVE", "FREE"):
            continue
        writer.writerow(
            [
                result.service,
                result.status,
                result.email or "",
                result.plan or "",
                result.country or "",
                result.profiles or "",
                result.next_billing or "",
                f"https://netflix.com/?nftoken={result.nftoken}" if result.nftoken else "",
                result.bundle.header() if result.bundle else "",
            ]
        )
    return buffer.getvalue()


def build_netscape_zip(results: Iterable[CheckResult], service: str = "") -> bytes:
    """One .txt per account, zipped — importable by any cookie extension."""
    buffer = io.BytesIO()
    used: dict[str, int] = {}
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        index = 0
        for result in results:
            if result.status not in ("ALIVE", "FREE") or not result.bundle:
                continue
            if service and result.service != service:
                continue
            index += 1
            base = _safe(result.bundle.label or result.email or f"account-{index}", f"account-{index}")
            if base in used:
                used[base] += 1
                base = f"{base}-{used[base]}"
            else:
                used[base] = 1
            archive.writestr(f"{base}.txt", result.bundle.to_netscape())
    buffer.seek(0)
    return buffer.read()


def rows_to_results(rows: list[dict[str, Any]]) -> list[CheckResult]:
    """Rebuild CheckResult objects from DB rows (for re-export)."""
    out: list[CheckResult] = []
    for row in rows:
        result = CheckResult(service=row.get("service") or "unknown", status=row.get("status") or "ERROR")
        result.reason = row.get("reason") or ""
        result.email = row.get("email")
        result.plan = row.get("plan")
        result.country = row.get("country")
        result.user_guid = row.get("user_guid")
        result.profiles = row.get("profiles")
        result.next_billing = row.get("next_billing")
        result.member_since = row.get("member_since")
        result.max_streams = row.get("max_streams")
        result.quality = row.get("quality")
        result.price = row.get("price")
        result.payment = row.get("payment")
        result.hold = row.get("hold")
        result.nftoken = row.get("nftoken")
        result.nftoken_expires = row.get("nftoken_expires")
        result.bundle = bundle_from_row(row)
        out.append(result)
    return out
