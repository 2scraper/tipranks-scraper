#!/usr/bin/env python3
"""page_fixture.py — turn a captured ticker page into a small test fixture.

A real /stocks/{ticker}/stock-analysis document is ~1 MB, most of it news,
AI-written analysis and price history that this repo never reads. This
keeps only what tipranks_parser.rating_from_loader() reads (plus a few
neighbouring fields), and writes it back in the page's own seroval syntax
(`$R[n]=` on every object and array, a bare `$R[n]` for a value seen
twice, `!0`/`!1`, `\\x3C` for "<"), so the fixture goes through the same
reader as the live page.

    python3 tools/page_fixture.py CAPTURE.html TICKER OUT.html

Never point it at a capture that carries cookies or account data; a ticker
page fetched without signing in carries neither.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tipranks_parser import read_router_state  # noqa: E402

_PROFILE_KEYS = (
    "id", "ticker", "name", "fullName", "assetClass", "currency", "sector", "industry",
    "isomic", "tradeOn", "marketCap", "marketCapCurrency", "peRatio", "price",
    "priceChange", "priceChangePercent", "session", "priceAsOf", "quoteLines",
    "smartScore", "smartScoreUpdatedAt", "analystConsensus", "fiftyTwoWeek",
)
_EARNINGS_CALL_KEYS = ("date", "period", "nextDate", "sentimentId", "priceAtCall")
_IDENT = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*$")


def _pick(obj, keys):
    return {k: obj[k] for k in keys if isinstance(obj, dict) and k in obj}


def prune(state: dict, ticker: str) -> dict:
    matches = []
    for match in state.get("matches") or []:
        kept = {k: v for k, v in match.items() if k != "l"}
        loader = match.get("l")
        if isinstance(loader, dict) and isinstance(loader.get("shell"), dict):
            shell = loader["shell"]
            page = loader.get("page") or {}
            kept["l"] = {
                "shell": {
                    **_pick(shell, ("assetClass", "ticker", "displayTicker", "slug", "quoteTicker")),
                    "profile": _pick(shell.get("profile"), _PROFILE_KEYS),
                },
                "page": {
                    **_pick(page, ("companyName", "ticker", "market", "fundamentals", "analysisDate")),
                    "earningsCall": _pick(page.get("earningsCall"), _EARNINGS_CALL_KEYS),
                },
            }
        elif "l" in match:
            kept["l"] = {}
        matches.append(kept)
    return {"matches": matches}


def _string(value: str) -> str:
    out = json.dumps(value, ensure_ascii=False)
    return out.replace("<", "\\x3C")


def serialize(value) -> str:
    seen = {}
    counter = [0]

    def emit(v):
        if isinstance(v, (dict, list)):
            if id(v) in seen:
                return f"$R[{seen[id(v)]}]"
            n = counter[0]
            counter[0] += 1
            seen[id(v)] = n
            if isinstance(v, dict):
                body = ",".join(
                    f"{k if _IDENT.match(k) else _string(k)}:{emit(x)}" for k, x in v.items()
                )
                return f"$R[{n}]={{{body}}}"
            return f"$R[{n}]=[{','.join(emit(x) for x in v)}]"
        if v is True:
            return "!0"
        if v is False:
            return "!1"
        if v is None:
            return "null"
        if isinstance(v, str):
            return _string(v)
        return repr(v)

    return emit(value)


def main(argv) -> int:
    if len(argv) != 3:
        print(__doc__.strip().splitlines()[-4].strip(), file=sys.stderr)
        return 2
    capture, ticker, out = argv
    state = read_router_state(Path(capture).read_text(encoding="utf-8"))
    if state is None:
        print("error: no router state in the capture", file=sys.stderr)
        return 1
    body = serialize(prune(state, ticker))
    Path(out).write_text(
        "<!DOCTYPE html><html lang=\"en-US\"><head><title>fixture</title></head><body>"
        f"<script data-tsr-stream-part=\"\">$_TSR.router=($R=>{body})($R[\"tsr\"])</script>"
        "</body></html>\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
