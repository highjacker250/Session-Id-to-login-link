#!/usr/bin/env python3
"""Run the checker from the shell — no Telegram needed.

    python cli.py cookies/                       # whole folder of Netscape files
    python cli.py combo.txt --nftoken            # batch file, build login links
    python cli.py one.json --json-out hits.json  # single account, json output
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from core import exporter
from core.checker import Checker
from core.cookies import parse_cookie_text

SUPPORTED = {".txt", ".json", ".cookies", ".cookie", ".csv"}


def collect(paths: list[str]) -> list[tuple[str, str]]:
    blocks: list[tuple[str, str]] = []
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            for child in sorted(path.rglob("*")):
                if child.is_file() and child.suffix.lower() in SUPPORTED:
                    blocks.append((child.name, child.read_text(errors="ignore")))
        elif path.is_file():
            blocks.append((path.name, path.read_text(errors="ignore")))
        elif raw == "-":
            blocks.append(("stdin", sys.stdin.read()))
        else:
            print(f"! not found: {raw}", file=sys.stderr)
    return blocks


async def run(args: argparse.Namespace) -> int:
    blocks = collect(args.inputs)
    if not blocks:
        print("nothing to check", file=sys.stderr)
        return 1

    bundles = []
    for label, text in blocks:
        bundles.extend(parse_cookie_text(text, source="file", label=label))
    if not bundles:
        print("no cookies parsed", file=sys.stderr)
        return 1

    print(f"parsed {len(bundles)} account(s) from {len(blocks)} input(s)")

    if args.expired_only:
        dead = [b for b in bundles if b.is_expired()]
        print(f"{len(dead)} locally expired")
        if dead:
            print("\n".join(f"  {b.label or 'account'}" for b in dead))
        return 0

    checker = Checker(
        concurrency=args.concurrency,
        timeout=args.timeout,
        generate_nftoken=not args.no_nftoken,
        nftoken_for_free=args.nftoken_for_free,
    )

    async def progress(done: int, total: int) -> None:
        print(f"  ... {done}/{total}", end="\r", flush=True)

    results = await checker.run(bundles, progress=progress)
    print()

    for index, result in enumerate(results, 1):
        print(
            f"[{index}] {result.service:<8} {result.status:<6} "
            f"{(result.plan or '-'):<18} {(result.country or '-'):<3} "
            f"{result.email or result.reason or ''}"
        )
        if result.nftoken:
            print(f"     nftoken: https://netflix.com/?nftoken={result.nftoken}")

    txt = exporter.build_txt(results, mode="full")
    out = Path(args.out)
    out.write_text(txt, encoding="utf-8")
    print(f"\nwrote {out}")

    if args.json_out:
        Path(args.json_out).write_text(exporter.build_json(results), encoding="utf-8")
        print(f"wrote {args.json_out}")

    alive = [r for r in results if r.status in ("ALIVE", "FREE")]
    print(f"alive={len(alive)} dead={sum(1 for r in results if r.status == 'DEAD')}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Cookie checker CLI")
    parser.add_argument("inputs", nargs="+", help="files, folders, or - for stdin")
    parser.add_argument("--concurrency", type=int, default=15)
    parser.add_argument("--timeout", type=int, default=25)
    parser.add_argument("--no-nftoken", action="store_true", help="skip NFToken generation")
    parser.add_argument("--nftoken-for-free", action="store_true")
    parser.add_argument("--expired-only", action="store_true", help="just list locally expired cookies")
    parser.add_argument("--out", default="results.txt")
    parser.add_argument("--json-out", default="")
    return asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
