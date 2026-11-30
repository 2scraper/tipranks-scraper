# Testing

## Two different claims, kept apart

`python3 smoke_test.py` proves the parsing/schema/exit-code logic is
correct against real captured data, without a browser. It does **not**
prove that a real browser session against the live site actually reaches
that logic — that's what a live run (further down) is for. Treat a green
`smoke_test.py` as "the code is correct given this input," not "this
works against tipranks.com right now."

## What `smoke_test.py` covers

- `tipranks_parser.read_ticker_page` builds the row from the page's
  router state, against fixtures cut from live captures of 2026-11-30
  with `tools/page_fixture.py` (`tipranks_aapl_stock_analysis.html`,
  `tipranks_brkb_stock_analysis.html`): every value it reads, percent
  turned into fractions, and None — never invented — for every column
  the page does not carry, for a missing block and for a wrong type.
- Only the site's own not-found page is `not_found`
  (`tipranks_zzzqxv_not_found.html`, the live HTTP 404 document's router
  script kept verbatim, raw NUL separators included). The retired
  `payload.json`'s JSON 404/400 is `parser_failed`, in the parser, in
  every engine's `fetch_one`, and end to end through `main()` (three
  tickers → exit 5, status `parser_failed`, not 4). Reverting the
  classification to "any 404 is not found" fails two of these checks.
- The router-state reader accepts the page's real syntax (bare `$R[n]`
  references, `\x3C`, `\"`, `void 0`, array holes) and raises on anything
  outside it (a `new Date(...)`, an unassigned reference, an unterminated
  string), which is reported as `parser_failed`.
- A Cloudflare challenge is `blocked`, also when it clears into the page
  (two documents) the engines read the second; a challenge phrase inside
  a served page's text does not make it a block.
- `is_allowed()` re-derives its robots.txt answers from the captured text
  itself (longest-match-wins), not a hardcoded conclusion.
- `output_writer.finish_run`'s outcome precedence
  (`remote_api_error > blocked > empty > partial > complete`), and that a
  zero-result run without `--allow-empty` writes neither the output file
  nor its `.meta.json` sidecar.
- All three engines actually reach `EXIT_REMOTE_API_ERROR` (5) when every
  requested ticker fails and none complete, and `EXIT_BLOCKED` (3) when
  every ticker was specifically blocked (a real 403/429) — both by
  injecting a fake `run()` per engine, not just trusting the exit codes
  are named correctly. Found live: this used to be broken — all three
  engines passed `remote_api_error=False`/`blocked=False`
  unconditionally, so a total network outage was indistinguishable from
  the site legitimately returning nothing (both landed on
  `EXIT_ZERO_PRODUCTS`), and a real block could never surface as
  anything but a generic failure. Fixed once in
  `output_writer.finish_run()` (auto-derives `remote_api_error` from
  `tickers_completed`/`failed_tickers`, the same way it already derived
  `partial`) plus a real 403/429 check in each engine's own fetch
  function. A genuine partial run (some tickers succeed, others fail)
  is separately checked to confirm it still reaches `EXIT_PARTIAL` and
  isn't swallowed by either fix above.
- `write_json`/`write_csv` round-trip the full `TickerRating` schema.
- `diff_runs.py` against two real `finish_run()` outputs correctly
  reports added/removed/rating-changed/price-target-changed/smart-score-changed.
- All three engines (`playwright_scraper.py`, `selenium_scraper.py`,
  `puppeteer_scraper.py`) import cleanly with **no** engine driver
  installed, and reject bad usage (no tickers, a robots.txt-disallowed
  path, an unreadable `--tickers-file`) identically, before any network
  call.
- Dead-proxy failover: `ProxyPool.replace_dead` goes to the next live
  proxy in file order (wrapping) and never drops the last one; every
  engine's fetch maps a `PROXY_DEAD_MARKERS` error to `proxy_dead` and
  anything else to `remote_api_error`. The relaunch itself needs a
  browser and was checked live: local `pproxy` relays (one with
  `--auth 0` and a password) behind two dead `127.0.0.1` ports.
- `--tickers-file` skips blank lines and `#` comments (whole-line and
  trailing) in all three engines, and a comments-only file is bad usage.
- pyppeteer's `installed_chrome()` returns a Chrome/Chromium only on
  Apple Silicon macOS (faked `sys.platform`/`platform.machine()` and a
  temporary app folder), and `main()` hands it to `run()` unless
  `--executable-path` or `--cdp-endpoint` is given.
- The credential scanner (`.github/ci_checks.py`) passes, and the
  Dockerfile (when present) strips the test suite and never `COPY`s a
  `.env`; the pyproject-version/CHANGELOG consistency check likewise —
  all three guarded to skip cleanly in contexts (like a Docker build's
  own stripped-down `COPY` list) that don't have every file. Found live:
  the pyproject/CHANGELOG check wasn't guarded yet and broke the actual
  `docker build` in CI the first time it ran for real, because
  `pyproject.toml`/`CHANGELOG.md` are (deliberately) never `COPY`'d into
  the image. Fixed alongside a second, older gap the same CI run
  exposed: `diff_runs.py` itself was missing from the Dockerfile's
  `COPY` list, so its own two tests failed with `ModuleNotFoundError`
  inside the image. Neither had ever been caught before because a real
  `docker build` had never actually been run anywhere until this
  project's first CI push.
- **2Captcha toolkit (added 2026-09-28)**: `env_config.ENV_KEYS` matches
  `.env.example` in both directions (also guarded to skip in a Docker
  build's stripped-down `COPY` list, the same class of bug the pyproject/
  CHANGELOG check above already had); placeholder/precedence handling;
  `proxy_pool` parsing/masking/credential redaction; `--scraper-api-cdp`
  requiring `--scraper-api`, both structurally (every engine defines the
  flags and wires `cdp_url` through) and behaviorally (a faked
  `TwoCaptchaClient.scrape_url` confirms the built connection URL
  actually carries the requested country/profile id, and that it stays
  `None` without the flag); that `--scraper-api` fetches
  the ticker page; a real fixture round-tripped
  through a faked `--scraper-api` response reaches `EXIT_OK`; a
  Cloudflare block-marker body reaches `EXIT_BLOCKED` the same way;
  `_maybe_solve_captcha`'s documented no-op contract (no client/policy
  "off" never touches the network); `--block-retries`; and Selenium's
  refusal of a credentialed `--cdp-endpoint`.

## What it does not cover

There is no `local_e2e_test.py` in this repo (a scraper with a
proxy pool and multi-page pagination needs one, to reproduce a
control-flow bug class that genuinely doesn't exist here — a single
ticker fetch has no rotation/pagination state to get wrong). The engine
scripts' actual browser-automation code (`page.goto`/`driver.get` of
the ticker page and reading its document back, per engine) is only proven
by a real live run, below — `smoke_test.py` never launches a browser at all.

The `EXIT_BLOCKED` path has now fired in a real, local (non-CI) headless
Playwright run during a pre-release audit: an HTTP 403 Cloudflare JS
challenge ("Just a moment...", a `__cf_chl_rt_tk` token on the final URL)
on the page navigation, after an earlier run from the same environment had
already completed successfully — a behavior-triggered challenge, not a
first-request block; `payload.json` fetched separately still answered 200
in the same session. `smoke_test.py` still proves the wiring
deterministically by injecting a fake blocked result; the live condition
cannot be provoked on demand and belongs to the scheduled canary.

## Live testing checklist

1. `pip install -r requirements-playwright.txt && playwright install chromium`
2. `python3 playwright_scraper.py --ticker AAPL --format json --out out.json` — inspect `out.json` and `out.json.meta.json` by hand. This is the single most important run: everything else here is a variation on it.
3. Repeat with `--ticker ZZZZINVALID` (or any ticker you know doesn't exist) — confirm it's recorded as a completed ticker contributing zero rows, not a failure.
4. Repeat with several real tickers at once, including one with a `.` in the symbol (e.g. `BRK.B`, confirmed live — see `tipranks_parser.py`).
5. Selenium: `pip install -r requirements-selenium.txt`, run the same commands against `selenium_scraper.py`. Confirm an invalid ticker is reported as not found from the site's own `{"msg": "ticker not found"}` answer (see that file's module docstring for why it differs from the other two engines).
6. Puppeteer: `pip install -r requirements-puppeteer.txt`, same commands against `puppeteer_scraper.py`.
7. `python3 diff_runs.py out1.json out2.json` against two real runs a few minutes apart — confirm `price target changed`/`smart score changed` behave sensibly (small moves are normal; see `tipranks_parser.py`'s note on the payload's own edge-cache TTL for why a very recent price can lag).
8. Grep the actual stdout/output files for anything unexpected — a credential should never leak into a log line or a `.meta.json` sidecar under a real failure, not just a simulated one — this matters more now than it did before 2026-09-28, since this repo has a real credential model today.
9. `docker build -t tipranks-scraper .` then `docker run --rm tipranks-scraper --ticker AAPL` — confirm the entrypoint works and the image doesn't ship `tests/`/`smoke_test.py`.
10. CI: this repo's `canary` workflow has two jobs. `canary-live` runs
    on a fresh Scraping Browser endpoint (secret `TWOCAPTCHA_KEY` plus
    variable `TIPRANKS_BROWSER_ACCOUNT_ID`, fetched by
    `tools/browser_endpoint.py`), else the `TIPRANKS_CDP_ENDPOINT` secret,
    else the `TIPRANKS_PROXY` secret, and is green only when all three tickers come back complete with
    company name, analyst count, consensus and price target present; a
    block, an empty or partial run, or a missing secret is red. (From
    2026-10-01 to 2026-10-15 every scheduled run from the bare runner was
    blocked with 0 rows while the old workflow stayed green, which is why a
    block is no longer a pass.) `canary-datacentre` runs from the runner's
    own IP, where a refusal (exit 3) is expected and reported as a notice;
    any other failure there is red. It also checks that the captured
    robots.txt Allow/Disallow rules still match the live file.

## The 2Captcha toolkit, for real

None of this is required for a normal run (see README "Local-first") —
these steps confirm the toolkit added 2026-09-28 actually works against
this site specifically, none of which has been exercised live yet.

11. **The 2Captcha REST API, with your real key** — confirms the key and
    hits a real, billed-nothing endpoint first:

    ```bash
    python3 -c "
    import env_config
    from scraper_api_client import TwoCaptchaClient
    args = type('A', (), {'twocaptcha_key': None, 'proxy': None, 'cdp_endpoint': None})()
    env_config.apply_env(args)
    c = TwoCaptchaClient(args.twocaptcha_key)
    print('balance: \$%.2f' % c.get_balance())
    "
    ```

12. **The residential proxy** (`--proxy` / `TIPRANKS_PROXY`), for real:

    ```bash
    python3 playwright_scraper.py --ticker AAPL --out /tmp/tipranks_proxy.json
    ```

13. **The Scraping Browser API** (`--cdp-endpoint`), for real —
    `TIPRANKS_CDP_ENDPOINT` in `.env` is picked up automatically:

    ```bash
    python3 playwright_scraper.py --ticker AAPL --out /tmp/tipranks_cdp.json
    ```

    Worth specifically testing here: whether a Scraping Browser API
    session (a different device identity/IP than whatever tripped the
    Cloudflare challenge in the original capture) avoids it entirely —
    that would be actual evidence for the mitigation, not just a
    documented hope. **Gotcha**, same as the rest of the family: if
    `.env` has both `TIPRANKS_CDP_ENDPOINT` and `TIPRANKS_PROXY` set, the
    code ignores `TIPRANKS_PROXY` and warns — a CDP session already
    carries its own exit IP. Comment out whichever you're not testing to
    test them in isolation. Selenium refuses a credentialed
    `--cdp-endpoint` outright (`EXIT_BAD_USAGE`) — use Playwright or
    Puppeteer for this step.

14. **The Scraper API** (`--scraper-api` / `--scraper-api-cdp`), for
    real:

    ```bash
    python3 playwright_scraper.py --ticker AAPL --scraper-api --out /tmp/tipranks_scraper_api.json
    python3 playwright_scraper.py --ticker AAPL --scraper-api --scraper-api-cdp \
        --scraper-api-country us --out /tmp/tipranks_scraper_api_cdp.json
    ```

    Both verified live on 2026-10-19 against the old `payload.json`
    route (see "Live pass" below); see "Live pass, 2026-11-30" for the
    page route.
    `smoke_test.py` only proves the `cdpurl` gets built correctly and
    reaches `scraper_api_client.scrape_url` — against a fake response,
    not a real 2Captcha task.

## What "done" looks like

`smoke_test.py` green with no engine installed, green again in each engine's
own virtualenv per CI's `engine-smoke` matrix, manually recorded live runs
against at least one real ticker per engine (step 5/6 above), and a Docker
image that builds and runs. Pull-request CI enforces the offline, import and
Docker portions; the scheduled canary live-tests Playwright only. Selenium
and Puppeteer live checks remain an explicit release checklist item.

## Live pass, 2026-11-30 (the page route)

From GitHub Actions runners (datacentre IPs) on branch
`fix/ticker-page-source`, through the repository's stored
`TIPRANKS_CDP_ENDPOINT` (a 2Captcha Scraping Browser session) unless
stated. Tickers: AAPL, BRK.B, MSFT, GOOGL, and the unknown ZZZQXV/ZZZQXW.

| Path | Result |
|---|---|
| `canary.yml` on 1de42c8: `canary-live`, Playwright over CDP, AAPL/MSFT/GOOGL | exit 0, `complete`, 3 rows with every core field, about 15 s |
| `canary.yml` on 1de42c8: `canary-datacentre`, Playwright from the runner's IP | exit 3, `blocked` (Cloudflare managed challenge); robots.txt matches the capture |
| Playwright over CDP, AAPL, ZZZQXV, BRK.B, ZZZQXW, MSFT | exit 0, `complete`, 3 rows; both unknown tickers completed with zero rows |
| pyppeteer over CDP, same five, before 8749796 | exit 6: every ticker after the first came back as an empty document (`goto()` resolved on the previous page's own same-document navigation) |
| pyppeteer over CDP, same five, on 8749796 | exit 0, `complete`, 3 rows; both unknown tickers completed with zero rows |
| `--scraper-api`, AAPL (one call) | exit 0, `complete`, 1 row: the Scraper API's document still carries the page state |
| Selenium from the runner's IP, AAPL | exit 3, `blocked` |
| curl, headless and headful Chromium from a datacentre server, no proxy | Cloudflare managed challenge (403, Turnstile); headful did not clear in 40 s |
| `TIPRANKS_PROXY` secret (residential proxy) | the proxy itself answered 407: not usable on this date, so no proxied run was made |

Not live-tested: Selenium through Cloudflare (it cannot use a
credentialed CDP endpoint, and no working proxy was available),
`--scraper-api-cdp`, `--fingerprint`. All three engines were also run in
a real Chromium 154 against a local HTTPS stand-in serving the captured
documents (AAPL, BRK.B behind a challenge that clears after 1.5 s, the
unknown ticker's 404, the retired JSON 404, a challenge that never
clears): each returned a row, a row, `not_found`, `parser_failed`,
`blocked` respectively.

## Live pass, 2026-10-19 (the retired payload.json route)

Run from a home Mac (Apple Silicon) behind a VPN, plus a 2Captcha US
residential proxy, the user's own Scraping Browser endpoint and a 2Captcha
key.

| Path | Result |
|---|---|
| Playwright / pyppeteer over `--cdp-endpoint` | complete (AAPL, MSFT, NVDA, GME, LUV, BRK.B; `ZZZZINVALID` completes with zero rows) |
| `--scraper-api` | complete; the cookie-less `payload.json` fetch matches what the browsers read |
| `--scraper-api --scraper-api-cdp` | complete after the 0.3.1 fix (built from `TIPRANKS_CDP_ENDPOINT`) |
| Local headless Playwright, pyppeteer, Selenium, no proxy (0.3.x: ticker page first) | exit 3, Cloudflare challenge on the ticker page; `--fingerprint` got only the first ticker, and not reliably |
| Same, 0.4.0 (straight to `payload.json`), from the same "burnt" VPN IP | complete on all three engines (8 tickers incl. `BRK.B` and an invalid one); 30 of 30 tickers in 11 s with Playwright |
| 0.4.0 through an authenticated HTTP proxy, with `--fingerprint`, Selenium `--headed` with a ru-RU locale, and the Docker image | complete |
| Selenium + authenticated proxy | credentials stripped by design (README), exit 5 |
| pyppeteer's own Chromium on Apple Silicon | crashes as documented; `--executable-path` to Google Chrome works |
| `diff_runs.py`, Docker image (no `tests/`, no `.env`; `--scraper-api` run inside it complete) | as documented |

No credential appeared in any log, output file or `.meta.json` sidecar.
