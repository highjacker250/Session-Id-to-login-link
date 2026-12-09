"""SQLite persistence so results survive restarts and stay searchable."""
from __future__ import annotations

import json
import time
from typing import Any, Optional

import aiosqlite

from .models import Bundle, CheckResult, Cookie

SCHEMA = """
CREATE TABLE IF NOT EXISTS batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    label TEXT,
    total INTEGER DEFAULT 0,
    alive INTEGER DEFAULT 0,
    free INTEGER DEFAULT 0,
    dead INTEGER DEFAULT 0,
    created_at INTEGER
);

CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER,
    user_id INTEGER NOT NULL,
    service TEXT,
    label TEXT,
    status TEXT,
    reason TEXT,
    email TEXT,
    plan TEXT,
    country TEXT,
    user_guid TEXT,
    profiles TEXT,
    next_billing TEXT,
    member_since TEXT,
    max_streams TEXT,
    quality TEXT,
    price TEXT,
    payment TEXT,
    hold TEXT,
    nftoken TEXT,
    nftoken_expires INTEGER,
    cookies_json TEXT,
    expires_at INTEGER,
    checked_at INTEGER
);

CREATE INDEX IF NOT EXISTS idx_accounts_user ON accounts(user_id);
CREATE INDEX IF NOT EXISTS idx_accounts_status ON accounts(user_id, status);
CREATE INDEX IF NOT EXISTS idx_accounts_service ON accounts(user_id, service);
CREATE INDEX IF NOT EXISTS idx_accounts_batch ON accounts(batch_id);
"""

COLUMNS = (
    "batch_id",
    "user_id",
    "service",
    "label",
    "status",
    "reason",
    "email",
    "plan",
    "country",
    "user_guid",
    "profiles",
    "next_billing",
    "member_since",
    "max_streams",
    "quality",
    "price",
    "payment",
    "hold",
    "nftoken",
    "nftoken_expires",
    "cookies_json",
    "expires_at",
    "checked_at",
)


class Store:
    def __init__(self, path: str = "data/bot.db"):
        self.path = path

    async def init(self) -> None:
        import os

        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        async with aiosqlite.connect(self.path) as db:
            await db.executescript(SCHEMA)
            await db.commit()

    # ------------------------------------------------------------------ #
    async def create_batch(self, user_id: int, label: str, total: int) -> int:
        async with aiosqlite.connect(self.path) as db:
            cursor = await db.execute(
                "INSERT INTO batches (user_id, label, total, created_at) VALUES (?, ?, ?, ?)",
                (user_id, label, total, int(time.time())),
            )
            await db.commit()
            return int(cursor.lastrowid)

    async def save_results(self, batch_id: int, user_id: int, results: list[CheckResult]) -> list[int]:
        now = int(time.time())
        rows = []
        for result in results:
            row = result.to_row(batch_id, user_id, now)
            rows.append(tuple(row[col] for col in COLUMNS))
        ids: list[int] = []
        async with aiosqlite.connect(self.path) as db:
            placeholders = ",".join("?" for _ in COLUMNS)
            for row in rows:
                cursor = await db.execute(
                    f"INSERT INTO accounts ({','.join(COLUMNS)}) VALUES ({placeholders})", row
                )
                ids.append(int(cursor.lastrowid))
            await db.execute(
                "UPDATE batches SET alive = ?, free = ?, dead = ? WHERE id = ?",
                (
                    sum(1 for r in results if r.status == "ALIVE"),
                    sum(1 for r in results if r.status == "FREE"),
                    sum(1 for r in results if r.status in ("DEAD", "ERROR")),
                    batch_id,
                ),
            )
            await db.commit()
        return ids

    # ------------------------------------------------------------------ #
    async def search(
        self,
        user_id: int,
        service: Optional[str] = None,
        status: Optional[str] = None,
        plan: Optional[str] = None,
        country: Optional[str] = None,
        has_nftoken: Optional[bool] = None,
        batch_id: Optional[int] = None,
        text: Optional[str] = None,
        expiring_days: Optional[int] = None,
        expired: Optional[bool] = None,
        subscribed: Optional[bool] = None,
        service_prefix: Optional[str] = None,
        limit: int = 200,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]

        if service:
            clauses.append("service = ?")
            params.append(service)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if plan:
            clauses.append("LOWER(plan) LIKE ?")
            params.append(f"%{plan.lower()}%")
        if country:
            clauses.append("UPPER(country) = ?")
            params.append(country.upper())
        if has_nftoken is True:
            clauses.append("nftoken IS NOT NULL AND nftoken != ''")
        elif has_nftoken is False:
            clauses.append("(nftoken IS NULL OR nftoken = '')")
        if batch_id:
            clauses.append("batch_id = ?")
            params.append(batch_id)
        if service_prefix:
            clauses.append("LOWER(service) LIKE ?")
            params.append(f"{service_prefix.lower()}%")
        if expiring_days is not None:
            now = int(time.time())
            clauses.append("expires_at IS NOT NULL AND expires_at > ? AND expires_at <= ?")
            params.extend([now, now + expiring_days * 86400])
        if expired is True:
            clauses.append("expires_at IS NOT NULL AND expires_at <= ?")
            params.append(int(time.time()))
        elif expired is False:
            clauses.append("(expires_at IS NULL OR expires_at > ?)")
            params.append(int(time.time()))
        if subscribed is True:
            clauses.append("plan IS NOT NULL AND plan != ''")
        elif subscribed is False:
            clauses.append("(plan IS NULL OR plan = '')")
        if text:
            like = f"%{text.lower()}%"
            clauses.append(
                "(LOWER(IFNULL(email,'')) LIKE ? OR LOWER(IFNULL(label,'')) LIKE ? "
                "OR LOWER(IFNULL(user_guid,'')) LIKE ? OR LOWER(IFNULL(profiles,'')) LIKE ? "
                "OR LOWER(IFNULL(country,'')) LIKE ?)"
            )
            params.extend([like] * 5)

        params.append(limit)
        params.append(max(0, offset))
        query = (
            f"SELECT * FROM accounts WHERE {' AND '.join(clauses)} "
            f"ORDER BY CASE status WHEN 'ALIVE' THEN 0 WHEN 'FREE' THEN 1 ELSE 2 END, id DESC "
            f"LIMIT ? OFFSET ?"
        )
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(query, params) as cursor:
                rows = await cursor.fetchall()
        return [dict(row) for row in rows]

    async def page_accounts(
        self, user_id: int, page: int = 0, per_page: int = 8, **filters: Any
    ) -> tuple[list[dict[str, Any]], int]:
        """One page of accounts + total count, for the picker."""
        rows = await self.search(
            user_id, limit=per_page, offset=max(0, page) * per_page, **filters
        )
        where = ["user_id = ?"]
        params: list[Any] = [user_id]
        for key in ("service", "status", "plan", "country"):
            value = filters.get(key)
            if value:
                where.append(f"{key} = ?")
                params.append(value)
        async with aiosqlite.connect(self.path) as db:
            async with db.execute(
                f"SELECT COUNT(*) FROM accounts WHERE {' AND '.join(where)}", params
            ) as cursor:
                row = await cursor.fetchone()
        return rows, int(row[0] if row else 0)

    async def get(self, user_id: int, account_id: int) -> Optional[dict[str, Any]]:
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT * FROM accounts WHERE id = ? AND user_id = ?", (account_id, user_id)
            ) as cursor:
                row = await cursor.fetchone()
        return dict(row) if row else None

    async def update_fields(self, user_id: int, account_id: int, **fields: Any) -> None:
        allowed = {
            "status", "reason", "email", "plan", "country", "profiles", "user_guid",
            "next_billing", "member_since", "max_streams", "quality", "price",
            "payment", "hold", "nftoken", "nftoken_expires", "expires_at", "checked_at",
            "label", "cookies_json",
        }
        payload = {k: v for k, v in fields.items() if k in allowed}
        if not payload:
            return
        sets = ", ".join(f"{key} = ?" for key in payload)
        params = list(payload.values()) + [account_id, user_id]
        async with aiosqlite.connect(self.path) as db:
            await db.execute(f"UPDATE accounts SET {sets} WHERE id = ? AND user_id = ?", params)
            await db.commit()

    async def stats(self, user_id: int) -> dict[str, Any]:
        async with aiosqlite.connect(self.path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                "SELECT status, COUNT(*) AS n FROM accounts WHERE user_id = ? GROUP BY status",
                (user_id,),
            ) as cursor:
                by_status = {row["status"]: row["n"] for row in await cursor.fetchall()}
            async with db.execute(
                "SELECT COUNT(*) AS n, COUNT(DISTINCT batch_id) AS batches FROM accounts WHERE user_id = ?",
                (user_id,),
            ) as cursor:
                row = await cursor.fetchone()
        return {
            "total": row["n"] if row else 0,
            "batches": row["batches"] if row else 0,
            "by_status": by_status,
        }

    async def delete_batch(self, user_id: int, batch_id: int) -> int:
        async with aiosqlite.connect(self.path) as db:
            cursor = await db.execute(
                "DELETE FROM accounts WHERE batch_id = ? AND user_id = ?", (batch_id, user_id)
            )
            await db.execute("DELETE FROM batches WHERE id = ? AND user_id = ?", (batch_id, user_id))
            await db.commit()
            return cursor.rowcount

    async def purge_user(self, user_id: int) -> None:
        async with aiosqlite.connect(self.path) as db:
            await db.execute("DELETE FROM accounts WHERE user_id = ?", (user_id,))
            await db.execute("DELETE FROM batches WHERE user_id = ?", (user_id,))
            await db.commit()


def bundle_from_row(row: dict[str, Any]) -> Bundle:
    try:
        raw = json.loads(row.get("cookies_json") or "[]")
    except Exception:
        raw = []
    cookies = [
        Cookie(
            name=item.get("name", ""),
            value=item.get("value", ""),
            domain=item.get("domain") or "",
            path=item.get("path") or "/",
            secure=bool(item.get("secure", True)),
            http_only=bool(item.get("httpOnly", False)),
            expires=int(item.get("expirationDate") or 0),
        )
        for item in raw
        if isinstance(item, dict) and item.get("name")
    ]
    return Bundle(cookies=cookies, label=row.get("label") or "")
