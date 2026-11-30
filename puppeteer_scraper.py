#!/usr/bin/env python3
"""puppeteer_scraper.py — Puppeteer (via pyppeteer) engine for
tipranks-scraper. Same CLI flags, exit codes, and `TickerRating` schema
as `playwright_scraper.py`; see that file's module
docstring for the shared flow and for the 2026-09-28 toolkit addition's
own rationale (why: a real Cloudflare block, not a confirmed CAPTCHA
widget — see that file and `captcha_solver.py`'s module docstrings for
the honesty caveat this engine inherits unchanged). Unlike Selenium,
pyppeteer's `page.goto()` returns a real response object with `.status`,
so not-found/blocked detection here matches Playwright's (a real HTTP
status), not the title-string fallback `selenium_scraper.py` needs — and,
like Playwright (unlike Selenium), this engine CAN open an authenticated
`ws://login:pass@host:port` CDP session, so it is the second engine able
to use the Scraping Browser API's own `Captcha.setAutoSolve` (Selenium's
limitation with credentialed CDP endpoints does not apply here).

**Named per-engine limitation, confirmed live, not a guess** (predates
the 2026-09-28 toolkit add): pyppeteer (unmaintained upstream) downloads
its own pinned Chromium build the first time it launches — confirmed to
resolve to revision 117.0.5938.0. On a real Apple Silicon Mac (macOS,
arm64) that exact binary launches (it answers `--version`) but then
segfaults (`SIGSEGV`, a `mach_port_rendezvous` XPC error in its log) on
an actual headless run — reproduced directly, outside pyppeteer, by
invoking the binary itself, not just inferred from pyppeteer's own
unhelpful `"Browser closed unexpectedly"` message. Playwright's and
Selenium's own browser/driver downloads were not affected on the same
machine, so this is specific to pyppeteer's old pinned revision, not this
site or this repo's code. The practical fix is `--executable-path`,
below: point this engine at an already-installed, working
Chrome/Chromium instead of pyppeteer's own broken bundled one. On an
Apple Silicon Mac without that flag, this engine looks for Google Chrome
or Chromium in /Applications (and ~/Applications) and uses it on its own
(installed_chrome()); the bundled one is only tried when neither is there.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import platform
import sys
import time
from datetime import datetime, timezone
from typing import List, Optional, Tuple
from urllib.parse import urlparse

try:
    from pyppeteer import connect as pyppeteer_connect
    from pyppeteer import launch as pyppeteer_launch
except ImportError:  # pragma: no cover - exercised by smoke_test.py with no engine installed
    pyppeteer_launch = None
    pyppeteer_connect = None

from captcha_solver import CaptchaType, SolveBudget, build_injection_script, solve_when_blocked
from env_config import apply_env, int_between, non_negative_int
from fingerprint_client import fetch_fingerprint, refuse_if_cdp, user_agent_from
from output_writer import EXIT_BAD_USAGE, EXIT_CRASH, finish_run, finish_without_fetch
import proxy_check
import proxy_meter
from proxy_pool import Proxy, ProxyParseError, ProxyPool, is_proxy_dead_error, load_proxies, redact_credentials
from scraper_api_client import TwoCaptchaAuthError, TwoCaptchaClient, TwoCaptchaError
from tipranks_parser import (
    BASE_URL,
    BLOCK_BODY_MARKERS,
    ROUTER_STATE_MARKER,
    is_allowed,
    looks_blocked,
    normalize_ticker,
    read_ticker_page,
    read_tickers_file,
    ticker_page_url,
    TickerRating,
)

log = logging.getLogger("tipranks.puppeteer")

ENGINE_NAME = "puppeteer"

# --- site-specific engine constants ---
NAV_TIMEOUT_MS = 30_000

# How long a Cloudflare challenge on the ticker page may take to clear
# itself (it reloads the page when it does) before the ticker is reported
# blocked.
CHALLENGE_SETTLE_S = 20

def _first_line(exc: Exception) -> str:
    """An exception's first line, credentials redacted: driver errors
    append whole call logs and stack traces after it."""
    lines = str(exc).strip().splitlines()
    return redact_credentials(lines[0] if lines else type(exc).__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# Where an installed Chrome/Chromium lives on macOS, in preference order.
_MAC_CHROME_APPS = (
    "Google Chrome.app/Contents/MacOS/Google Chrome",
    "Chromium.app/Contents/MacOS/Chromium",
)


def installed_chrome(app_dirs: Tuple[str, ...] = ("/Applications", "~/Applications")) -> Optional[str]:
    """An installed Chrome/Chromium to use instead of the bundled one, or None.

    Only on Apple Silicon macOS, the one platform where pyppeteer's pinned
    Chromium is confirmed to segfault (module docstring). Everywhere else,
    including the Docker image, the bundled browser works and stays the
    default.
    """
    if sys.platform != "darwin" or platform.machine() != "arm64":
        return None
    for apps in app_dirs:
        for app in _MAC_CHROME_APPS:
            path = os.path.join(os.path.expanduser(apps), app)
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return path
    return None


async def _launch(
    *, headless: bool, executable_path: Optional[str], proxy: Optional[Proxy], cdp_endpoint: Optional[str],
):
    if cdp_endpoint:
        try:
            return await pyppeteer_connect(browserWSEndpoint=cdp_endpoint, defaultViewport=None)
        except Exception as exc:
            raise RuntimeError(f"CDP connection failed: {redact_credentials(str(exc))}") from None
    args = ["--no-sandbox", "--disable-dev-shm-usage"]
    if proxy is not None:
        args.append(proxy.pyppeteer_launch_arg())
    kwargs = dict(headless=headless, args=args)
    if executable_path:
        # Bypass pyppeteer's own bundled Chromium download entirely (see
        # module docstring: that pinned revision is confirmed to segfault
        # on at least one real machine) in favor of an already-installed,
        # working Chrome/Chromium.
        kwargs["executablePath"] = executable_path
    return await pyppeteer_launch(**kwargs)


async def _authenticate_if_needed(page, proxy: Optional[Proxy]) -> None:
    # Not `page.authenticate()`: pyppeteer implements it with
    # Network.setRequestInterception, which current Chrome no longer has
    # ("'Network.setRequestInterception' wasn't found", seen live
    # 2026-10-19). The Fetch domain is what Puppeteer itself moved to.
    if proxy is None:
        return
    auth = proxy.pyppeteer_auth_dict()
    if not auth:
        return
    client = page._client

    async def _continue(event: dict) -> None:
        try:
            await client.send("Fetch.continueRequest", {"requestId": event["requestId"]})
        except Exception:  # noqa: BLE001 — the request may be gone by now
            pass

    async def _answer(event: dict) -> None:
        # Credentials go to the proxy only, never to a site's own challenge.
        if event.get("authChallenge", {}).get("source") == "Proxy":
            response = {"response": "ProvideCredentials", **auth}
        else:
            response = {"response": "Default"}
        try:
            await client.send("Fetch.continueWithAuth", {"requestId": event["requestId"], "authChallengeResponse": response})
        except Exception:  # noqa: BLE001
            pass

    client.on("Fetch.requestPaused", lambda e: asyncio.ensure_future(_continue(e)))
    client.on("Fetch.authRequired", lambda e: asyncio.ensure_future(_answer(e)))
    await client.send("Fetch.enable", {"handleAuthRequests": True, "patterns": [{"urlPattern": "*"}]})


async def _stop_proxy_auth(page) -> None:
    """Turn request interception off before the browser closes: a paused
    request answered while the target is going away leaves pyppeteer's own
    inner future with an unretrieved "Target closed" error on stderr."""
    try:
        await page._client.send("Fetch.disable")
    except Exception:  # noqa: BLE001 — closing anyway
        pass


async def _enable_scraping_browser_auto_solve(page) -> None:
    """Only meaningful over --cdp-endpoint. Never fatal — an
    unsupported/unavailable CDP domain just means no auto-solve, not a
    crashed run."""
    try:
        client = await page.target.createCDPSession()
        client.on("Captcha.detected", lambda *_: log.info("[Scraping Browser API] captcha detected"))
        client.on("Captcha.solveFinished", lambda *_: log.info("[Scraping Browser API] captcha solved"))
        client.on("Captcha.solveFailed", lambda *_: log.warning("[Scraping Browser API] captcha solve failed"))
        await client.send("Captcha.setAutoSolve", {"autoSolve": True, "options": [{"type": "*"}]})
    except Exception as exc:  # noqa: BLE001 — optional enhancement, never fatal
        log.warning("Captcha.setAutoSolve unavailable on this CDP session (continuing without it): %s", exc)


async def _document_body(doc) -> str:
    try:
        return await doc[2]
    except Exception:  # noqa: BLE001 — a body the browser already dropped
        return ""


async def fetch_one_async(page, ticker: str) -> Tuple[Optional[TickerRating], Optional[str]]:
    """Same contract as playwright_scraper.fetch_one: (rating_or_None,
    error_kind), never raises. Opens the ticker page and reads its
    document's HTTP body (the page's own script removes the embedded state
    from the DOM once it has run, so page.content() never has it).

    The document is taken from the page's `response` events, never from
    goto()'s return value: the page makes a same-document navigation of
    its own shortly after loading, and a goto() issued meanwhile resolved
    on THAT one — None, with page.url still the previous ticker's (live
    over the Scraping Browser, 2026-11-30: every ticker after the first
    came back empty). Only documents for this ticker's path count. A
    Cloudflare challenge gets CHALLENGE_SETTLE_S to clear itself: it
    reloads the page when it does, and the newest document is read."""
    url = ticker_page_url(ticker)
    path = urlparse(url).path
    docs: List[tuple] = []

    def on_response(response) -> None:
        try:
            request = response.request
            if request.resourceType != "document" or request.frame is not page.mainFrame:
                return
            if urlparse(response.url).path.lower() != path:
                return
            docs.append((response.status, response.url, asyncio.ensure_future(response.text())))
        except Exception:  # noqa: BLE001 — never let an event handler raise
            return

    page.on("response", on_response)
    try:
        try:
            await page.goto(url, {"waitUntil": "domcontentloaded", "timeout": NAV_TIMEOUT_MS})
        except Exception as exc:
            if is_proxy_dead_error(str(exc)):
                return None, "proxy_dead"
            log.warning("Could not fetch %s: %s", ticker, _first_line(exc))
            return None, "remote_api_error"
        started = time.monotonic()
        while True:
            if docs:
                status, doc_url, _ = docs[-1]
                body = await _document_body(docs[-1])
                if ROUTER_STATE_MARKER in body or not looks_blocked(status, doc_url, body):
                    break
                if time.monotonic() - started >= CHALLENGE_SETTLE_S:
                    break
            elif time.monotonic() - started >= NAV_TIMEOUT_MS / 1000:
                break
            await asyncio.sleep(0.25)
    finally:
        page.remove_listener("response", on_response)

    if not docs:
        log.warning("%s: no document arrived for %s", ticker, url)
        return None, "remote_api_error"
    status, doc_url, _ = docs[-1]
    return read_ticker_page(
        await _document_body(docs[-1]), ticker, status=status, url=doc_url,
        source_url=url, scraped_at=_now_iso(),
    )


def _fetch_one_via_scraper_api(
    ticker: str, *, client: TwoCaptchaClient, timeout: int, cdp_url: Optional[str],
) -> Tuple[Optional[TickerRating], Optional[str]]:
    """Identical logic to playwright_scraper.py's own copy — duplicated
    per engine per this family's own convention. A plain
    `requests` call (via TwoCaptchaClient.scrape_url), not pyppeteer —
    nothing here needs `await`."""
    url = ticker_page_url(ticker)
    try:
        result = client.scrape_url(url, timeout=timeout, cdp_url=cdp_url)
    except TwoCaptchaAuthError as exc:
        log.error("Scraper API: %s", exc)
        return None, "remote_api_error"
    except TwoCaptchaError as exc:
        log.error("Scraper API request failed — treating as remote_api_error, not a crash: %s", exc)
        return None, "remote_api_error"
    return read_ticker_page(
        result.body or "", ticker, status=result.target_status, url="",
        source_url=url, scraped_at=_now_iso(),
    )


async def _maybe_solve_captcha(
    *, client: Optional[TwoCaptchaClient], page, ticker: str, policy: str, min_score: float,
    budget: SolveBudget,
) -> None:
    """Async equivalent of playwright_scraper.py's own helper — same
    "called only from an already-confirmed blocked outcome, no-op is
    expected" contract, see that function's docstring."""
    if client is None or policy == "off" or budget.remaining <= 0:
        return
    try:
        html = await page.content()
    except Exception:
        return
    result = solve_when_blocked(
        client=client, page_url=page.url, html=html,
        count_product_links=lambda _h: 0,
        extra_markers=BLOCK_BODY_MARKERS, min_score=min_score,
        budget=budget,
    )
    action = result.get("action")
    if action == "solved":
        log.info("Captcha solved for %s (%s) — injecting and will retry.", ticker, result.get("captcha_type"))
        script = build_injection_script(CaptchaType(result["captcha_type"]), result["token"])
        if script:
            try:
                await page.evaluate(script)
            except Exception as exc:
                log.warning("Captcha injection script failed for %s: %s", ticker, exc)
    elif action in ("warning_no_key", "warning_solver_error"):
        log.warning("Captcha solve attempt for %s: %s (%s)", ticker, action, result.get("detail"))
    elif action == "detected_unidentified_widget":
        log.info(
            "%s: a bot-challenge marker matched but no known solvable widget was found — "
            "expected here (see captcha_solver.py's module docstring), not a bug.",
            ticker,
        )


async def run_async(
    tickers: List[str], *,
    headless: bool = True,
    executable_path: Optional[str] = None,
    proxy_pool: Optional[ProxyPool] = None,
    cdp_endpoint: Optional[str] = None,
    user_agent: Optional[str] = None,
    client: Optional[TwoCaptchaClient] = None,
    solve_captcha_policy: str = "when-blocked",
    min_score: float = 0.3,
    block_retries: int = 0,
    block_media: bool = False,
    meter: Optional["proxy_meter.ProxyMeter"] = None,
) -> Tuple[List[TickerRating], List[str], List[str], List[str], List[str]]:
    """Returns (ratings, tickers_completed, failed_tickers,
    blocked_tickers, parser_failed_tickers) — same contract as playwright_scraper.run(). See
    that function's own docstring for the proxy policy (one proxy per
    run; a dead one is replaced from --proxy-file), which applies
    unchanged here."""
    if pyppeteer_launch is None:
        raise RuntimeError("pyppeteer is not installed")

    ratings: List[TickerRating] = []
    completed: List[str] = []
    failed: List[str] = []
    blocked: List[str] = []
    parser_failed: List[str] = []

    proxy = proxy_pool.next() if proxy_pool else None
    try:
        browser = await _launch(
            headless=headless, executable_path=executable_path, proxy=proxy, cdp_endpoint=cdp_endpoint,
        )
    except RuntimeError as exc:
        log.error("CDP connection failed — treating as remote_api_error, not a crash: %s", exc)
        return ratings, completed, list(tickers), blocked, parser_failed

    page = None
    try:
        page = await browser.newPage()
        if user_agent:
            await page.setUserAgent(user_agent)
        await _authenticate_if_needed(page, proxy)
        if block_media and not cdp_endpoint:
            await proxy_check.install_pyppeteer(page)
        await proxy_meter.install_pyppeteer(page, meter)
        if cdp_endpoint:
            await _enable_scraping_browser_auto_solve(page)

        warned_last_proxy = False
        try:
            for ticker in tickers:
                rating = None
                error_kind = None
                # One paid-solve allowance per ticker, shared by every retry.
                budget = SolveBudget()
                for attempt in range(block_retries + 1):
                    if meter is not None:
                        meter.check()
                    rating, error_kind = await fetch_one_async(page, ticker)
                    while error_kind == "proxy_dead":
                        replacement = proxy_pool.replace_dead(proxy) if proxy_pool and proxy else None
                        if replacement is None:
                            if not warned_last_proxy:
                                log.warning(
                                    "Cannot get through proxy %s and there is no other proxy to switch to.",
                                    proxy.masked() if proxy else "(none)",
                                )
                                warned_last_proxy = True
                            error_kind = "remote_api_error"
                            break
                        log.warning("Proxy %s is dead — switching to %s.", proxy.masked(), replacement.masked())
                        if proxy.pyppeteer_auth_dict():
                            await _stop_proxy_auth(page)
                        await browser.close()
                        page = None
                        proxy = replacement
                        browser = await _launch(
                            headless=headless, executable_path=executable_path, proxy=proxy, cdp_endpoint=None,
                        )
                        page = await browser.newPage()
                        if user_agent:
                            await page.setUserAgent(user_agent)
                        await _authenticate_if_needed(page, proxy)
                        if block_media:
                            await proxy_check.install_pyppeteer(page)
                        await proxy_meter.install_pyppeteer(page, meter)
                        if meter is not None:
                            meter.check()
                        rating, error_kind = await fetch_one_async(page, ticker)
                    if error_kind != "blocked":
                        break
                    # Over --cdp-endpoint, 2Captcha's own auto-solve (armed
                    # above) already had its chance inside fetch_one_async()'s
                    # own navigation — a second, LOCAL solve attempt here
                    # would be redundant (captcha_solver.py's own module
                    # docstring).
                    # Only solve when a retry follows: a token bought on the
                    # last attempt would never be used.
                    if client is not None and not cdp_endpoint and attempt < block_retries:
                        await _maybe_solve_captcha(
                            client=client, page=page, ticker=ticker,
                            policy=solve_captcha_policy, min_score=min_score,
                            budget=budget,
                        )
                    if attempt < block_retries:
                        log.warning(
                            "Blocked fetching %s (attempt %d/%d) — retrying on the same session.",
                            ticker, attempt + 1, block_retries + 1,
                        )
                if error_kind == "blocked":
                    failed.append(ticker)
                    blocked.append(ticker)
                    continue
                if error_kind == "remote_api_error":
                    failed.append(ticker)
                    continue
                if error_kind == "parser_failed":
                    failed.append(ticker)
                    parser_failed.append(ticker)
                    continue
                completed.append(ticker)
                if rating is not None:
                    ratings.append(rating)
        except proxy_meter.ProxyBudgetExceeded as exc:
            # Every ticker not yet done is unattempted: its data was not
            # obtained, so it counts as failed, and main() reports the run
            # as stopped by the proxy budget.
            log.error("Stopping: %s. The ratings already gathered are kept.", exc)
            failed.extend(t for t in tickers if t not in completed and t not in failed)
    finally:
        if page is not None and proxy is not None and proxy.pyppeteer_auth_dict():
            await _stop_proxy_auth(page)
        await browser.close()

    return ratings, completed, failed, blocked, parser_failed


def run(
    tickers: List[str], *,
    headless: bool = True,
    executable_path: Optional[str] = None,
    proxy_pool: Optional[ProxyPool] = None,
    cdp_endpoint: Optional[str] = None,
    user_agent: Optional[str] = None,
    client: Optional[TwoCaptchaClient] = None,
    solve_captcha_policy: str = "when-blocked",
    min_score: float = 0.3,
    block_retries: int = 0,
    block_media: bool = False,
    meter: Optional["proxy_meter.ProxyMeter"] = None,
) -> Tuple[List[TickerRating], List[str], List[str], List[str], List[str]]:
    # A loop of our own: asyncio.get_event_loop() with none set warns
    # (DeprecationWarning) on every run since Python 3.12. Left open, not
    # asyncio.run(): pyppeteer's exit handlers still run on this loop.
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    return loop.run_until_complete(
        run_async(
            tickers, headless=headless, executable_path=executable_path,
            proxy_pool=proxy_pool, cdp_endpoint=cdp_endpoint, user_agent=user_agent,
            client=client, solve_captcha_policy=solve_captcha_policy, min_score=min_score,
            block_retries=block_retries, block_media=block_media, meter=meter,
        )
    )


def _run_via_scraper_api(
    tickers: List[str], *, client: TwoCaptchaClient, timeout: int, cdp_url: Optional[str],
    block_retries: int,
) -> Tuple[List[TickerRating], List[str], List[str], List[str], List[str]]:
    """Identical to playwright_scraper.py's own copy — no browser
    concepts apply in this mode, plain synchronous calls."""
    ratings: List[TickerRating] = []
    completed: List[str] = []
    failed: List[str] = []
    blocked: List[str] = []
    parser_failed: List[str] = []

    for ticker in tickers:
        rating = error_kind = None
        for attempt in range(block_retries + 1):
            rating, error_kind = _fetch_one_via_scraper_api(ticker, client=client, timeout=timeout, cdp_url=cdp_url)
            if error_kind != "blocked":
                break
            if attempt < block_retries:
                log.warning(
                    "Blocked fetching %s via Scraper API (attempt %d/%d) — retrying.",
                    ticker, attempt + 1, block_retries + 1,
                )
        if error_kind == "blocked":
            failed.append(ticker)
            blocked.append(ticker)
            continue
        if error_kind == "remote_api_error":
            failed.append(ticker)
            continue
        if error_kind == "parser_failed":
            failed.append(ticker)
            parser_failed.append(ticker)
            continue
        completed.append(ticker)
        if rating is not None:
            ratings.append(rating)

    return ratings, completed, failed, blocked, parser_failed


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ticker", action="append", dest="tickers", default=[])
    parser.add_argument("--tickers-file", default=None)
    parser.add_argument("--format", choices=["json", "csv"], default="json")
    parser.add_argument("--out", default="tipranks_results.json")
    parser.add_argument("--allow-empty", action="store_true")
    parser.add_argument("--headed", action="store_true")
    parser.add_argument(
        "--executable-path",
        default=None,
        help="Use an already-installed Chrome/Chromium instead of this engine's own "
        "bundled-browser download (see module docstring for why puppeteer_scraper.py "
        "in particular may need this).",
    )
    parser.add_argument(
        "--block-retries", type=non_negative_int, default=2,
        help="On a blocked outcome, retry that ticker on the SAME browser/session (same exit IP, "
             "same device identity) this many extra times before giving up — 'retry before you "
             "rotate', not a proxy/session swap. Default 2, matching the rest of the family.",
    )
    parser.add_argument("--proxy", default=None, help="A single proxy, e.g. http://login:pass@host:port (or set TIPRANKS_PROXY)")
    parser.add_argument("--proxy-file", default=None, help="One proxy per line, same formats as --proxy")
    parser.add_argument("--proxy-shuffle", action="store_true")
    proxy_check.add_media_flags(parser)
    proxy_meter.add_budget_flag(parser)
    parser.add_argument("--twocaptcha-key", default=None, help="(or set TWOCAPTCHA_KEY)")
    parser.add_argument("--captcha-api", default=None, help="Override the 2Captcha API base URL (testing only)")
    parser.add_argument(
        "--solve-captcha", choices=["off", "when-blocked", "always"], default="when-blocked",
        help="'always' is accepted for CLI parity with other 2scraper tools, but behaves the same "
             "as 'when-blocked' here — this repo has no 'products already present' state a captcha "
             "solve should be skipped for (a ticker fetch is either blocked or it isn't).",
    )
    parser.add_argument("--min-score", type=float, default=0.3, help="Minimum acceptable reCAPTCHA v3 score (2Captcha's minScore task field)")
    parser.add_argument("--cdp-endpoint", default=None, help="Connect to a remote CDP session (e.g. the 2Captcha Scraping Browser API) instead of launching locally (or set TIPRANKS_CDP_ENDPOINT) — opt-in, not required for a normal run")
    parser.add_argument("--fingerprint", action="store_true", help="Fetch and apply a 2Captcha Fingerprint API profile (ignored with --cdp-endpoint — see fingerprint_client.refuse_if_cdp)")
    parser.add_argument("--fp-tags", default=None, help="Fingerprint API filter, e.g. 'Windows,Chrome'")
    parser.add_argument("--fp-country", default=None, help="Fingerprint API filter, e.g. 'us'")
    parser.add_argument(
        "--scraper-api", action="store_true",
        help="Fetch via 2Captcha's Scraper API (scraper.2captcha.com) instead of launching any local "
             "or --cdp-endpoint browser. Requires --twocaptcha-key/TWOCAPTCHA_KEY. It fetches the ticker "
             "page and reads the same embedded page state as the browser engines; a document "
             "without that state is a parser failure (exit 5/6), never an empty result. --headed/--executable-path/--proxy/"
             "--cdp-endpoint/--fingerprint are all IGNORED in this mode (a single static fetch per "
             "ticker has no browser session, and brings its own exit IP/device) — set together, "
             "they log a warning rather than silently doing nothing.",
    )
    parser.add_argument("--scraper-api-timeout", type=int_between(1, 120), default=60, help="Seconds 2Captcha itself waits for the target page to finish loading (1-120, their limit)")
    parser.add_argument("--scraper-api-url", default=None, help="Override the Scraper API base URL (testing only)")
    parser.add_argument(
        "--scraper-api-cdp", action="store_true",
        help="Route --scraper-api's fetch through a 2Captcha Scraping Browser CDP session (their "
             "'cdpurl' field on the Scraper API task) instead of their own default pool — chaining "
             "two 2Captcha products together, not a caller-supplied --cdp-endpoint (that flag stays "
             "ignored in --scraper-api mode). Requires --scraper-api. WIRED BUT NOT YET LIVE-TESTED "
             "— see scraper_api_client.TwoCaptchaClient.scraping_browser_connection_url/scrape_url's "
             "own docstrings and TESTING.md.",
    )
    parser.add_argument("--scraper-api-country", default=None, help="Exit country for --scraper-api-cdp's Scraping Browser session, e.g. 'us' (ignored without --scraper-api-cdp)")
    parser.add_argument("--scraper-api-profile-id", default=None, help="Reuse a specific Scraping Browser profile id across runs for --scraper-api-cdp, instead of the default pool (ignored without --scraper-api-cdp)")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    apply_env(args)

    tickers = list(args.tickers)
    if args.tickers_file:
        try:
            tickers.extend(read_tickers_file(args.tickers_file))
        except OSError as exc:
            print(f"error: could not read --tickers-file: {exc}", file=sys.stderr)
            return EXIT_BAD_USAGE

    try:
        tickers = list(dict.fromkeys(normalize_ticker(t) for t in tickers if t.strip()))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_BAD_USAGE
    if not tickers:
        print("error: no tickers given (use --ticker or --tickers-file)", file=sys.stderr)
        return EXIT_BAD_USAGE

    for ticker in tickers:
        path = f"/stocks/{ticker.lower()}/stock-analysis"
        if not is_allowed(path):
            print(f"error: robots.txt disallows {path}", file=sys.stderr)
            return EXIT_BAD_USAGE

    if args.scraper_api_cdp and not args.scraper_api:
        print("error: --scraper-api-cdp requires --scraper-api", file=sys.stderr)
        return EXIT_BAD_USAGE

    started_at = time.time()
    meter = None

    if args.scraper_api:
        if not args.twocaptcha_key:
            print("error: --scraper-api requires --twocaptcha-key/TWOCAPTCHA_KEY", file=sys.stderr)
            return EXIT_BAD_USAGE
        if (args.headed or args.executable_path or args.proxy or args.proxy_file or args.fingerprint
                or (args.cdp_endpoint and not args.scraper_api_cdp)):
            log.warning(
                "--scraper-api ignores --headed/--executable-path/--proxy/--proxy-file/"
                "--cdp-endpoint/--fingerprint — this mode brings its own exit IP/device via "
                "2Captcha's own infrastructure, see --scraper-api's help text."
            )
        if (args.scraper_api_country or args.scraper_api_profile_id) and not args.scraper_api_cdp:
            log.warning(
                "--scraper-api-country/--scraper-api-profile-id are ignored without "
                "--scraper-api-cdp — there is no Scraping Browser session for them to apply to."
            )
        client = TwoCaptchaClient(args.twocaptcha_key, api_base=args.captcha_api, scraper_api_base=args.scraper_api_url)
        cdp_url = None
        if args.scraper_api_cdp:
            if not args.cdp_endpoint:
                print(
                    "error: --scraper-api-cdp needs your Scraping Browser endpoint (--cdp-endpoint or "
                    "TIPRANKS_CDP_ENDPOINT): its login and password are separate from the API key",
                    file=sys.stderr,
                )
                return EXIT_BAD_USAGE
            try:
                cdp_url = client.scraping_browser_connection_url(
                    args.cdp_endpoint, country=args.scraper_api_country, profile_id=args.scraper_api_profile_id,
                )
            except ValueError as exc:
                print(f"error: --cdp-endpoint: {exc}", file=sys.stderr)
                return EXIT_BAD_USAGE
        try:
            ratings, completed, failed, blocked_tickers, parser_failed = _run_via_scraper_api(
                tickers, client=client, timeout=args.scraper_api_timeout, cdp_url=cdp_url,
                block_retries=args.block_retries,
            )
        except Exception as exc:
            print(f"crash: {exc}", file=sys.stderr)
            return EXIT_CRASH
    else:
        # No `pyppeteer_launch is None` guard here on purpose — see
        # selenium_scraper.py's identical comment at the equivalent spot.
        # run_async() already raises RuntimeError("pyppeteer is not
        # installed") for that case (checked above, inside run_async()),
        # and run()'s own try/except already turns that into EXIT_CRASH.
        # A pre-check here would run unconditionally, BEFORE run() is
        # even called — breaking smoke_test.py's fake_run_* checks, which
        # monkeypatch `run` itself to a fake that doesn't need a real
        # driver at all. Confirmed live: this exact duplicate check only
        # looked correct in a sandbox that happened to have pyppeteer
        # installed; on a real machine without it, every fake-run check
        # for this engine failed with EXIT_CRASH instead of exercising
        # the fake at all.

        proxies = []
        try:
            proxies = load_proxies(args.proxy, args.proxy_file)
        except ProxyParseError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return EXIT_BAD_USAGE
        pool = ProxyPool(proxies, shuffle=args.proxy_shuffle) if proxies else None
        if args.cdp_endpoint and pool is not None:
            log.warning("Ignoring --proxy: a --cdp-endpoint session already carries its own exit IP.")
            pool = None

        # One request through the proxy before a browser exists: a 407 or
        # 402 from the gateway ends the run here, in seconds, instead of
        # surfacing as a navigation timeout. Only when the local proxy is
        # actually used: over --cdp-endpoint the remote browser has its own.
        refused = None if args.cdp_endpoint else proxy_check.gate(pool, BASE_URL)
        if refused:
            return finish_without_fetch(
                args.out, stop_reason=refused.stop_reason, engine=ENGINE_NAME,
                tickers_requested=tickers, started_at=started_at)
        block_media = proxy_check.block_media(args, pool, remote=bool(args.cdp_endpoint))
        meter = proxy_meter.start(args, pool, remote=bool(args.cdp_endpoint))

        captcha_client = None
        if args.twocaptcha_key and (args.solve_captcha != "off" or args.fingerprint):
            captcha_client = TwoCaptchaClient(args.twocaptcha_key, api_base=args.captcha_api)

        user_agent = None
        cdp_refused_fingerprint = args.fingerprint and refuse_if_cdp(args.cdp_endpoint)
        if args.fingerprint and not cdp_refused_fingerprint:
            if captcha_client is None:
                log.warning("--fingerprint requested but no --twocaptcha-key/TWOCAPTCHA_KEY set — continuing without one.")
            else:
                profile = fetch_fingerprint(captcha_client, tags=args.fp_tags, country=args.fp_country)
                if profile:
                    user_agent = user_agent_from(profile)

        executable_path = args.executable_path
        if not executable_path and not args.cdp_endpoint:
            executable_path = installed_chrome()
            if executable_path:
                log.info("Using installed Chrome at %s (pyppeteer's bundled Chromium crashes on Apple Silicon).",
                         executable_path)

        try:
            ratings, completed, failed, blocked_tickers, parser_failed = run(
                tickers,
                headless=not args.headed,
                executable_path=executable_path,
                proxy_pool=pool,
                cdp_endpoint=args.cdp_endpoint,
                user_agent=user_agent,
                client=captcha_client,
                solve_captcha_policy=args.solve_captcha,
                min_score=args.min_score,
                block_retries=args.block_retries,
                block_media=block_media,
                meter=meter,
            )
        except Exception as exc:
            print(f"crash: {exc}", file=sys.stderr)
            if "Browser closed unexpectedly" in str(exc) and not executable_path and not args.cdp_endpoint:
                # pyppeteer's own pinned Chromium segfaults on Apple Silicon (module docstring).
                print(
                    "hint: pyppeteer's bundled Chromium could not start; point --executable-path at an "
                    "installed Chrome, e.g. \"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome\"",
                    file=sys.stderr,
                )
            return EXIT_CRASH

    return finish_run(
        ratings=ratings,
        out_path=args.out,
        fmt=args.format,
        engine=ENGINE_NAME,
        tickers_requested=tickers,
        tickers_completed=completed,
        failed_tickers=failed,
        blocked=bool(blocked_tickers),
        parser_failed_tickers=parser_failed,
        remote_api_error=(
            bool(set(failed) - set(blocked_tickers)) and not completed
        ),
        allow_empty=args.allow_empty,
        started_at=started_at,
        extra_meta=proxy_meter.finish(args, None),
        budget_exceeded=bool(meter is not None and meter.exceeded),
    )


if __name__ == "__main__":
    sys.exit(main())
