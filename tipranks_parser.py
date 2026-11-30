"""tipranks_parser.py — the only file in this repo carrying tipranks.com
knowledge. Facts below come from live captures; each says when.

Scope: one stock's ticker page,
`https://www.tipranks.com/stocks/{ticker}/stock-analysis`, and nothing
else (no screeners, insider or hedge fund pages).

The data source (since November 2026)
-------------------------------------
- The site is a TanStack Start app. The server embeds the page's loader
  data in the HTML as one inline script,
  `$_TSR.router=($R=>$R[0]={...})($R["tsr"])`, serialised with seroval.
  `read_router_state()` reads that expression as data (it is never
  executed); the grammar it accepts is documented next to the reader.
- The page's own JavaScript REMOVES that script from the DOM once it has
  run, so a rendered DOM (page.content(), page_source) never has it: the
  engines read the HTTP body of the document instead (Selenium, which
  cannot, re-reads it with an in-page fetch: a second request for the page
  unless the browser's cache answers it).
- `state.matches` lists the matched routes. The stock route's match has
  `l` (loader data) with `shell.profile` (name, currency, price,
  `smartScore`, `analystConsensus` {buy, hold, sell, total, priceTarget,
  upsidePercent, ratingId, lastRatingDate}) and `page` (fundamentals,
  earningsCall {date, nextDate}, ...). `ratingId` is the site's display
  string ("Moderate Buy"); it fills both consensus columns verbatim.
  Percentages are percent (-4.14); the columns keep fractions (-0.0414).
- An unknown ticker (live 2026-11-30: ZZZQXV) is HTTP 404 with the same
  router state, its stock-route match `s: "notFound"` and
  `e: {isNotFound: true}`. That, and only that, is "not found".
- The `stock-analysis/payload.json` endpoint earlier versions read answers
  every ticker with HTTP 404 `{"data":null,"error":"not found"}` (live
  2026-11-17 and 2026-11-30, AAPL/MSFT/TSLA; it still served data on
  2026-11-02). Read as "ticker not found", it made every run a false
  genuine-empty result (exit 4); any 404/400 without the page's own state
  is now a parser failure (exit 5, or 6 beside other rows).
- Not on this page, so None in every row: the high/low price target and
  the "best analysts" consensus (the /forecast tab), dividend amounts and
  dates (the dividends tab), EPS figures, and the insider / hedge fund /
  retail investor / news / blogger columns (their own tabs). Smart Score
  is on this page and not on /forecast, which is why this tab is the one
  fetched. Only the dividend yield, the last and next earnings dates and
  the price come from this page beyond the consensus.
- `/api/*` and `/_tr/serverFn/` (the app's own data calls) are disallowed
  by robots.txt; the ticker page is not. `is_allowed()` evaluates the
  captured robots.txt below, longest match wins.

Access (2026-11-30)
-------------------
- Cloudflare answers the page with a managed challenge (HTTP 403
  "Just a moment...", Turnstile) to a datacentre IP, curl and headful
  Chromium alike; it did not clear within 40 s. Through the 2Captcha
  Scraping Browser API the page came back 200 on the first navigation
  (AAPL, BRK.B) and 404 for the unknown ticker. The engines give a
  challenge time to clear itself before reporting the ticker blocked.
- Edge: Fastly in front of Cloudflare (observed 2026-09/10).
- `price`/`priceAsOf` is the last session's price ("regular"), not a
  real-time quote.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger("tipranks.parser")

BASE_URL = "https://www.tipranks.com"
TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9.-]{0,31}$")

# Cloudflare's challenge page: HTTP 403, body "Just a moment..." with its
# inline `_cf_chl_opt` config (present whatever language the page is shown
# in: a Russian-locale Chrome gets "Один момент…", seen 2026-10-19), and
# `__cf_chl_rt_tk` in the URL after its own redirect. Since November 2026
# the page is a managed challenge that loads Turnstile (cType 'managed').
# `cdn-cgi/challenge-platform` is NOT usable: Cloudflare also loads it on
# normal pages. These are consulted only for a document WITHOUT the page's
# router state (looks_blocked), so the same words in a served page's news
# text cannot read as a block.
BLOCK_BODY_MARKERS = ("just a moment", "_cf_chl_opt")
BLOCK_URL_MARKERS = ("__cf_chl_rt_tk",)
BLOCKED_STATUSES = (403, 429)

# Verbatim capture of https://www.tipranks.com/robots.txt (single
# `User-agent: *` group), re-captured 2026-11-30. Kept as a literal string, not a hand-written
# summary, so `is_allowed()` re-derives the answer from the real rules
# rather than from a conclusion that can go stale silently.
ROBOTS_TXT_CAPTURE = """\
# robotstxt.org

User-agent: *
Sitemap: https://www.tipranks.com/sitemap.xml
Disallow: /bin/
Disallow: /ValueWalk/
Disallow: /downloads/
Disallow: /client/
Disallow: /Views/
Disallow: /thank-you/
Disallow: /news/pre-market-movers/
Disallow: /news/market-movers/
Disallow: /news/class-action/
Disallow: /research-tools/*
Disallow: /smart-investor/home
Disallow: /userdisclaimer
Disallow: /tv/results/*
Disallow: /api/*
Disallow: /challenge/*
Disallow: /*?*s=
Disallow: /*?*id=
Disallow: /*?*hash=
Disallow: /*?*llf=
Disallow: /*?*ticker=
Disallow: /_tr/serverFn/
Disallow: /_tr/api/
Disallow: /sign-up?redirectTo
Disallow: /sign-in?redirectTo
Allow: /insiders
Allow: /insiders/*
Allow: /investors/*
Sitemap:https://www.tipranks.com/sitemap-articles-news/index.xml
Sitemap:https://www.tipranks.com/sitemap-articles-news/recent.xml
"""


def parse_robots_rules(text: str) -> List[tuple]:
    """Parse robots.txt text into (directive, pattern) pairs for the
    (only) `User-agent: *` group. Order preserved; matching is
    longest-pattern-wins per the documented robots.txt convention, not
    first-match or last-match."""
    rules = []
    for line in text.splitlines():
        line = line.strip()
        if line.lower().startswith("allow:"):
            rules.append(("allow", line.split(":", 1)[1].strip()))
        elif line.lower().startswith("disallow:"):
            value = line.split(":", 1)[1].strip()
            if value:  # a bare "Disallow:" with no value means "allow all"
                rules.append(("disallow", value))
    return rules


_ROBOTS_RULES = parse_robots_rules(ROBOTS_TXT_CAPTURE)


def _pattern_to_regex(pattern: str) -> re.Pattern:
    # robots.txt "*" matches any sequence; the whole pattern is a prefix
    # match unless it ends in "$" (none of TipRanks' rules do).
    escaped = re.escape(pattern).replace(r"\*", ".*")
    return re.compile("^" + escaped)


def is_allowed(path: str) -> bool:
    """True if `path` (e.g. "/stocks/aapl/stock-analysis") is allowed by
    the captured robots.txt, using longest-matching-rule-wins. No
    matching rule at all means allowed (robots.txt's own default)."""
    best_len = -1
    best_directive = "allow"
    for directive, pattern in _ROBOTS_RULES:
        regex = _pattern_to_regex(pattern)
        if regex.match(path) and len(pattern) > best_len:
            best_len = len(pattern)
            best_directive = directive
    return best_directive == "allow"


def normalize_ticker(raw: str) -> str:
    """Return a canonical ticker safe to interpolate into a URL path.

    TipRanks is case-insensitive and a dot is confirmed live (BRK.B). A
    hyphen is accepted as a conventional ticker separator, while slashes,
    query delimiters, whitespace inside the symbol, and dot-segments are
    rejected so the URL checked against robots.txt is the URL the browser
    actually requests.
    """
    ticker = raw.strip().upper()
    if not TICKER_RE.fullmatch(ticker) or ".." in ticker:
        raise ValueError(
            f"invalid ticker {raw!r}: expected 1-32 letters, digits, dots or hyphens"
        )
    return ticker


def read_tickers_file(path: str) -> List[str]:
    """Read a --tickers-file: one ticker per line.

    Blank lines and ``#`` comments are skipped, whole-line ones like
    --proxy-file's and trailing ones (``AAPL  # Apple``) too; ``#`` can
    never be part of a ticker (see normalize_ticker). Raises OSError when
    the file cannot be read.
    """
    with open(path, "r", encoding="utf-8") as f:
        return [t for t in (line.split("#", 1)[0].strip() for line in f) if t]


def ticker_page_url(ticker: str) -> str:
    return f"{BASE_URL}/stocks/{normalize_ticker(ticker).lower()}/stock-analysis"


@dataclass
class TickerRating:
    """One ticker's stock-analysis snapshot. Not the family's `Product`
    dataclass — that schema is for marketplace listings
    with a price/brand/sku, none of which exist here. This is a new,
    domain-appropriate schema for analyst-consensus data; the exit-code
    contract in `output_writer.py` is still shared with the rest of the
    2scraper family, since that part is genuinely site-agnostic.

    Column order is unchanged from the payload.json era so existing CSV
    consumers keep their positions. The columns the stock-analysis page
    does not carry (module docstring) stay None; `best_*` is never filled
    from the all-analysts consensus, as they measure different analyst
    populations.
    """

    ticker: str
    source: str
    source_url: str
    scraped_at: str

    company_name: Optional[str] = None
    currency: Optional[str] = None

    smart_score: Optional[int] = None
    smart_score_updated: Optional[str] = None

    # "all analysts" consensus — the headline Buy/Hold/Sell rating.
    consensus_rating_id: Optional[str] = None
    consensus_rating_label: Optional[str] = None
    analyst_count: Optional[int] = None
    buy_count: Optional[int] = None
    hold_count: Optional[int] = None
    sell_count: Optional[int] = None
    price_target_average: Optional[float] = None
    price_target_high: Optional[float] = None
    price_target_low: Optional[float] = None
    price_target_upside: Optional[float] = None  # fraction, e.g. -0.018 = -1.8%

    # "best performing analysts" consensus — TipRanks' own subset.
    best_consensus_rating_id: Optional[str] = None
    best_consensus_rating_label: Optional[str] = None
    best_analyst_count: Optional[int] = None
    best_buy_count: Optional[int] = None
    best_hold_count: Optional[int] = None
    best_sell_count: Optional[int] = None
    best_price_target_average: Optional[float] = None

    # Best-effort; see module docstring's note on stale/cached quotes.
    current_price: Optional[float] = None
    current_price_asof: Optional[str] = None
    current_price_source: Optional[str] = None  # the page's session label, e.g. "regular"

    # Everything below is appended after the original columns so an
    # existing CSV consumer's column positions stay put. Dates are the
    # site's own ISO strings; sentiment labels its own ids (module
    # docstring, "Beyond the analyst consensus").
    dividend_amount: Optional[float] = None  # the latest declared dividend, per payment
    dividend_ex_date: Optional[str] = None
    dividend_pay_date: Optional[str] = None
    dividend_frequency: Optional[str] = None  # e.g. "quarterly"
    dividend_annualized_payout: Optional[float] = None
    dividend_yield: Optional[float] = None  # fraction
    dividend_payout_ratio: Optional[float] = None  # fraction
    next_dividend_amount: Optional[float] = None  # only once declared
    next_dividend_ex_date: Optional[str] = None
    next_dividend_pay_date: Optional[str] = None

    last_earnings_date: Optional[str] = None
    last_earnings_eps: Optional[float] = None
    last_earnings_eps_estimate: Optional[float] = None
    next_earnings_date: Optional[str] = None
    next_earnings_time: Optional[str] = None  # "PreMarket", "AfterHours" or "Unknown"
    next_earnings_eps_estimate: Optional[float] = None
    next_earnings_revenue_estimate: Optional[float] = None

    insider_sentiment: Optional[str] = None
    insider_signal: Optional[float] = None  # 0-1
    insider_net_usd: Optional[float] = None  # + buying, - selling
    hedge_fund_sentiment: Optional[str] = None
    hedge_fund_signal: Optional[float] = None  # 0-1
    hedge_fund_net_shares: Optional[float] = None  # net change in shares held
    investor_sentiment: Optional[str] = None  # TipRanks retail portfolios
    investor_signal: Optional[float] = None  # 0-1
    investor_change_7d: Optional[float] = None  # change in share of portfolios holding it
    investor_change_30d: Optional[float] = None
    news_sentiment: Optional[str] = None
    news_sentiment_score: Optional[float] = None  # 0-1
    news_bullish_ratio: Optional[float] = None  # fraction of articles
    news_articles_last_week: Optional[int] = None
    news_articles_weekly_average: Optional[float] = None
    blogger_sentiment: Optional[str] = None
    blogger_bullish_ratio: Optional[float] = None
    blogger_opinion_count: Optional[int] = None


def _dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _number(value: Any) -> Optional[float]:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _fraction(percent: Any) -> Optional[float]:
    """The page states shares in percent (-4.14 = -4.14%); the columns
    hold fractions (-0.0414), as they did from payload.json."""
    value = _number(percent)
    return value / 100 if value is not None else None


# --- the page's router state ------------------------------------------------
#
# TanStack Start serialises its loader data with seroval into one inline
# script, `$_TSR.router=($R=>$R[0]={...})($R["tsr"])`. On every capture
# so far (2026-11-29/30) that expression was made of literals only:
# objects with bare or quoted keys, arrays, double-quoted strings with JS
# escapes, numbers, `!0`/`!1`, `null`, `void 0`, and `$R[n]=value` /
# `$R[n]` for values the serialiser numbers. It is read here as data: a
# small reader for exactly that grammar, never evaluated as JavaScript.
# Anything outside the grammar raises RouterStateError, which the caller
# reports as a parser failure rather than guessing.

ROUTER_STATE_MARKER = "$_TSR.router=($R=>"

_NUMBER_RE = re.compile(r"-?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_KEY_RE = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*|\d+")
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}


class RouterStateError(ValueError):
    """The page's router state is present but not in the grammar above."""


class _SerovalReader:
    def __init__(self, text: str, pos: int):
        self.text = text
        self.pos = pos
        self.refs: Dict[int, Any] = {}

    def _fail(self, what: str) -> RouterStateError:
        return RouterStateError(f"{what} at offset {self.pos}: {self.text[self.pos:self.pos + 40]!r}")

    def _skip_ws(self) -> None:
        text, pos = self.text, self.pos
        while pos < len(text) and text[pos] in " \t\r\n":
            pos += 1
        self.pos = pos

    def _peek(self) -> str:
        self._skip_ws()
        if self.pos >= len(self.text):
            raise self._fail("unexpected end")
        return self.text[self.pos]

    def value(self) -> Any:
        char = self._peek()
        text, pos = self.text, self.pos
        if text.startswith("$R[", pos):
            end = text.find("]", pos + 3)
            if end < 0 or not text[pos + 3:end].isdigit():
                raise self._fail("bad reference")
            index = int(text[pos + 3:end])
            self.pos = end + 1
            if self.pos < len(text) and text[self.pos] == "=":
                self.pos += 1
                result = self.value()
                self.refs[index] = result
                return result
            if index not in self.refs:
                raise self._fail(f"reference $R[{index}] before its value")
            return self.refs[index]
        if char == "{":
            return self._object()
        if char == "[":
            return self._array()
        if char == '"':
            return self._string()
        for literal, result in (("!0", True), ("!1", False), ("null", None), ("void 0", None)):
            if text.startswith(literal, pos):
                self.pos = pos + len(literal)
                return result
        match = _NUMBER_RE.match(text, pos)
        if match:
            self.pos = match.end()
            token = match.group()
            return float(token) if any(c in token for c in ".eE") else int(token)
        raise self._fail("unsupported value")

    def _string(self) -> str:
        text = self.text
        pos = self.pos + 1
        out: List[str] = []
        while True:
            if pos >= len(text):
                raise self._fail("unterminated string")
            char = text[pos]
            if char == '"':
                self.pos = pos + 1
                return "".join(out)
            if char != "\\":
                out.append(char)
                pos += 1
                continue
            escape = text[pos + 1:pos + 2]
            if escape == "u":
                out.append(chr(int(text[pos + 2:pos + 6], 16)))
                pos += 6
            elif escape == "x":
                out.append(chr(int(text[pos + 2:pos + 4], 16)))
                pos += 4
            else:
                out.append(_ESCAPES.get(escape, escape))
                pos += 2

    def _object(self) -> Dict[str, Any]:
        self.pos += 1
        result: Dict[str, Any] = {}
        while True:
            char = self._peek()
            if char == "}":
                self.pos += 1
                return result
            if char == '"':
                key = self._string()
            else:
                match = _KEY_RE.match(self.text, self.pos)
                if not match:
                    raise self._fail("bad key")
                key = match.group()
                self.pos = match.end()
            if self._peek() != ":":
                raise self._fail("expected ':'")
            self.pos += 1
            result[key] = self.value()
            if self._peek() == ",":
                self.pos += 1

    def _array(self) -> List[Any]:
        self.pos += 1
        result: List[Any] = []
        while True:
            char = self._peek()
            if char == "]":
                self.pos += 1
                return result
            if char == ",":  # a hole
                result.append(None)
                self.pos += 1
                continue
            result.append(self.value())
            if self._peek() == ",":
                self.pos += 1


def read_router_state(html: str) -> Optional[Dict[str, Any]]:
    """The page's router state, or None when the document carries none (a
    challenge page, a JSON error, a truncated body). Raises
    RouterStateError when it is there but cannot be read."""
    start = (html or "").find(ROUTER_STATE_MARKER)
    if start < 0:
        return None
    state = _SerovalReader(html, start + len(ROUTER_STATE_MARKER)).value()
    if not isinstance(state, dict):
        raise RouterStateError("router state is not an object")
    return state


def _route_matches(state: Dict[str, Any]) -> List[Dict[str, Any]]:
    matches = state.get("matches")
    return [m for m in matches if isinstance(m, dict)] if isinstance(matches, list) else []


def _ticker_loader(state: Dict[str, Any], ticker: str) -> Optional[Dict[str, Any]]:
    """The loader data of the matched stock route whose shell names this
    ticker. The root route's own match carries no shell; a page for a
    different ticker (a renamed symbol, say) does not count as this one."""
    wanted = normalize_ticker(ticker)
    for match in _route_matches(state):
        loader = _dict(match.get("l"))
        shell = _dict(loader.get("shell"))
        if str(shell.get("ticker") or "").upper() == wanted:
            return loader
    return None


def _ticker_not_found(state: Dict[str, Any], ticker: str) -> bool:
    """True only for the site's own not-found answer for THIS ticker: the
    stock route's match for its slug with status "notFound" and an error
    flagged `isNotFound` (live 2026-11-30: /stocks/zzzqxv/stock-analysis,
    HTTP 404). Nothing else is read as "this ticker does not exist"."""
    slug = normalize_ticker(ticker).lower()
    for match in _route_matches(state):
        segments = str(match.get("i") or "").split("\x00")
        if "stocks" not in segments or slug not in segments:
            continue
        if match.get("s") == "notFound" and _dict(match.get("e")).get("isNotFound") is True:
            return True
    return False


def looks_blocked(status: Optional[int], url: str, body: str) -> bool:
    """A Cloudflare refusal: HTTP 403/429, or its challenge page's own
    markers in the final URL or the body. Only consulted for a document
    WITHOUT router state, so a marker string inside a served page's news
    text cannot turn real content into a block."""
    if status in BLOCKED_STATUSES:
        return True
    if any(marker in (url or "").lower() for marker in BLOCK_URL_MARKERS):
        return True
    return any(marker in (body or "").lower() for marker in BLOCK_BODY_MARKERS)


def rating_from_loader(
    loader: Dict[str, Any], ticker: str, *, source_url: str, scraped_at: str
) -> TickerRating:
    """Build a TickerRating from the stock route's loader data. Every field
    is optional at every level; a block the page leaves out stays None."""
    shell = _dict(loader.get("shell"))
    profile = _dict(shell.get("profile"))
    consensus = _dict(profile.get("analystConsensus"))
    page = _dict(loader.get("page"))
    fundamentals = _dict(page.get("fundamentals"))
    earnings_call = _dict(page.get("earningsCall"))
    rating_id = consensus.get("ratingId")
    return TickerRating(
        ticker=normalize_ticker(ticker),
        source="tipranks",
        source_url=source_url,
        scraped_at=scraped_at,
        company_name=profile.get("name") or page.get("companyName"),
        currency=profile.get("currency"),
        smart_score=_number(profile.get("smartScore")),
        smart_score_updated=profile.get("smartScoreUpdatedAt"),
        consensus_rating_id=rating_id,
        consensus_rating_label=rating_id,
        analyst_count=_number(consensus.get("total")),
        buy_count=_number(consensus.get("buy")),
        hold_count=_number(consensus.get("hold")),
        sell_count=_number(consensus.get("sell")),
        price_target_average=_number(consensus.get("priceTarget")),
        price_target_upside=_fraction(consensus.get("upsidePercent")),
        current_price=_number(profile.get("price")),
        current_price_asof=profile.get("priceAsOf"),
        current_price_source=profile.get("session") if _number(profile.get("price")) is not None else None,
        dividend_yield=_fraction(fundamentals.get("dividendYieldPercent")),
        last_earnings_date=earnings_call.get("date"),
        next_earnings_date=earnings_call.get("nextDate"),
    )


def read_ticker_page(
    body: str, ticker: str, *, status: Optional[int], url: str = "", source_url: str, scraped_at: str
) -> Tuple[Optional[TickerRating], Optional[str]]:
    """(rating, None) or (None, error_kind) for one fetched ticker page.

    error_kind is "not_found" only for the site's own not-found page for
    this ticker (`_ticker_not_found`). Otherwise, with no rating:
    "blocked" for a Cloudflare refusal; "parser_failed" for a document
    that was served but yields no data for the ticker, including a 404 or
    400 that is NOT the site's page (the retired
    `stock-analysis/payload.json` has answered every ticker with a JSON
    `{"data":null,"error":"not found"}` 404 since November 2026, and
    reading that as "ticker not found" made every run look like a genuine
    empty result); "remote_api_error" for a 5xx or an empty answer."""
    try:
        state = read_router_state(body)
    except RouterStateError as exc:
        log.warning("%s: the page's router state could not be read (%s)", ticker, exc)
        return None, "parser_failed"
    if state is None:
        if looks_blocked(status, url, body):
            return None, "blocked"
        if not body or (status is not None and status >= 500):
            log.warning("%s: HTTP %s from %s with %s", ticker, status, url or source_url,
                        f"{len(body)} bytes and no page state" if body else "an empty document")
            return None, "remote_api_error"
        log.warning(
            "%s: HTTP %s from %s carries no page state for this ticker (%d bytes) — "
            "not the site's own not-found page, so this is not read as an empty result",
            ticker, status, url or source_url, len(body),
        )
        return None, "parser_failed"
    loader = _ticker_loader(state, ticker)
    if loader is not None:
        return rating_from_loader(loader, ticker, source_url=source_url, scraped_at=scraped_at), None
    if _ticker_not_found(state, ticker):
        return None, "not_found"
    log.warning("%s: page state present but no stock data for this ticker (HTTP %s)", ticker, status)
    return None, "parser_failed"
