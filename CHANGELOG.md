# Changelog

All notable changes to this project are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versioning follows
[SemVer](https://semver.org/) as closely as a CLI toolkit can manage.

## [Unreleased]

> **The data now comes from the ticker page itself.** tipranks.com's
> `stock-analysis/payload.json` answers every ticker with HTTP 404 since
> November 2026, and this tool reported that as "ticker not found": every
> run exited **4** with zero rows, as if the tickers did not exist. Runs now
> collect real ratings again (verified live, see `TESTING.md`), and many
> columns are now always empty (see Changed). Cloudflare challenges the
> page from datacentre IPs, so a local run there exits **3**; the 2Captcha
> Scraping Browser API (`--cdp-endpoint`) got through on 2026-11-30.

> **Behaviour changes.** (1) A run through a local proxy now makes one
> pre-check request before starting a browser. A proxy that answers
> **HTTP 407** or **402** ends the run with **exit 5** and
> `<out>.latest_attempt.meta.json` (`status: failed`, `stop_reason:
> proxy_auth_failed` / `proxy_balance_exhausted`) instead of timing out.
> (2) Through a local proxy, images, video/audio and fonts are **no longer
> downloaded**; `--load-media` (or `TIPRANKS_LOAD_MEDIA=1`) restores them.
> Runs without a proxy or over `--cdp-endpoint` are unchanged.
> (3) A run through a local proxy now **stops at 10 MB of proxy traffic** by
> default (`--proxy-budget-mb`, `0` = no cap): it keeps its ratings and exits
> **6** (**5** with none) with `stop_reason: proxy_budget_exceeded`, and it
> always writes `<out>.latest_attempt.meta.json`.

### Added

- `tools/browser_endpoint.py`: writes a 2Captcha browser account's current
  `connectionUri` into `.env` as `TIPRANKS_CDP_ENDPOINT` (mode 0600).
  - It reads it from `GET /browser/accounts`, and prefers the profile's URI
    over the account's own.
  - The key comes from `TWOCAPTCHA_KEY`, never from argv.
  - Output shows only the URI's scheme, host and port.
  - The key is redacted from every error, including the API's own text.
  - An HTTP error prints the API's `errorCode`.
  - Exit codes: 2 bad usage, 3 no such account, 4 API failure, 5 no usable
    URI.
- CI only: the `canary-live` job takes a fresh endpoint before each run.
  - It does this when the `TWOCAPTCHA_KEY` secret and the
    `TIPRANKS_BROWSER_ACCOUNT_ID` repository variable are both set.
  - Otherwise it falls back to the `TIPRANKS_CDP_ENDPOINT` secret, then to
    `TIPRANKS_PROXY`. A stored endpoint was refused with `401 deny_no_user`
    about two days after it was set.
  - The key, the variable and the stored endpoint reach only the step
    that chooses the exit (`.github/canary_endpoint.py`), and the scrape
    reads the endpoint from `.env`.
  - The job fails, naming what is missing, when nothing is usable, or when
    the configured fresh fetch failed with nothing stored to fall back on.
  - Offline checks run against a stub API on 127.0.0.1:
    - account found, with and without a profile;
    - unknown account;
    - HTTP 401 with an `errorCode`;
    - an error status inside a 200;
    - a transport error carrying the URL;
    - missing key and malformed id;
    - every path the exit chooser can take;
    - the workflow wiring.

    No path prints the key.
- `proxy_meter.py`: per-run proxy traffic meter and budget, in all three
  engines, only through a local proxy. Playwright sums `request.sizes()`;
  pyppeteer and Selenium count CDP `Network.loadingFinished.encodedDataLength`
  plus each request's own size. Over budget, Playwright aborts new requests
  in a route and pyppeteer/Selenium block every URL over CDP, and the run
  stops before its next ticker. New sidecar fields `proxy_bytes`,
  `proxy_budget_bytes`, `proxy_budget_exceeded`; a closing log line
  `Proxy traffic: X.X MB of Y MB budget`. `--proxy-budget-mb` and
  `TIPRANKS_PROXY_BUDGET_MB` (in `.env.example`).
- CI only: both canary runs pass `--proxy-budget-mb 10` and write their
  proxy traffic to the step summary; a run that hit the cap fails with
  `::error::stopped: proxy budget 10 MB exceeded` (`.github/proxy_traffic.py`).
- Offline checks: the meter against known CDP and Playwright sizes, an HTTP
  client through a byte-counting stub proxy, the sidecars and exit codes
  over budget, each engine's `run()` loop stopping before the next ticker,
  `main()` metering only through a local proxy, the canary steps and their
  summary script. An opt-in real-browser check (`PROXY_METER_BROWSER=1`)
  compares each driver's count with a stub proxy's.

- `proxy_check.py`: the proxy pre-check (one CONNECT plus `HEAD /robots.txt`
  on www.tipranks.com, no third-party service) and media blocking for all
  three engines. The 407 message names `TIPRANKS_PROXY` and says the
  gateway refused the credential (or the traffic balance is exhausted); a
  402 says the proxy traffic/balance is exhausted. Neither prints the login
  or the password. A proxy that does not answer keeps the existing
  behaviour.
- `--load-media` on all three engines, and `TIPRANKS_LOAD_MEDIA` in
  `.env.example`.
- `ProxyPool.peek()`, so the pre-check checks the proxy the run is about
  to use without skipping it.
- Offline checks: a stub proxy that answers 407/402/200 or nothing, each
  engine driven to exit 5 without a browser on a 407, the attempt sidecar,
  no pre-check over `--cdp-endpoint`, the blocking decision per engine, the
  Playwright route handler, the pyppeteer Fetch patterns, the Selenium
  blocked-URL list, and each engine's `run()` installing blocking only when
  asked.

### Changed

- `sample_output.json` / `.csv` re-captured from the ticker page (AAPL, 2026-12-01, the canary's `canary-live` run through the Scraping Browser API). The previous sample (2026-10-20) came from the retired `payload.json` route and filled columns the page does not carry; README's Example output shows the new row.
- Every engine (and `--scraper-api`) reads `https://www.tipranks.com/stocks/{ticker}/stock-analysis` and takes the data from the router state the site's server embeds in that page's HTML (TanStack Start, seroval syntax). It is read as data by a small reader for the literal syntax the page uses, never executed. The page's own script removes that state from the DOM once it runs, so Playwright and pyppeteer read the document's HTTP body, and Selenium re-reads the document with an in-page `fetch` (a second request for the page unless the browser's cache answers it).
- Every engine gives a Cloudflare challenge on the page 20 s to clear itself before it reports the ticker blocked.
- pyppeteer takes the page document from its `response` events, not from `goto()`'s return value: over the Scraping Browser the page makes a same-document navigation of its own after loading, and a `goto()` issued meanwhile returned `None` with the previous ticker's URL, so every ticker after the first came back empty.
- Filled from the page: `company_name`, `currency`, `smart_score`, `smart_score_updated`, `consensus_rating_id`, `consensus_rating_label`, `analyst_count`, `buy_count`, `hold_count`, `sell_count`, `price_target_average`, `price_target_upside`, `current_price`, `current_price_asof`, `current_price_source`, `dividend_yield`, `last_earnings_date`, `next_earnings_date`.
  - `consensus_rating_id` is now the site's display string, the same as the label (`"Moderate Buy"`, was `"moderateBuy"`). `diff_runs.py` compares the label, so a run from before and one from after this change do not report a rating change.
  - `current_price_source` is the page's session label (`"regular"`), was `open`/`pre`/`daily`/`daily_history`.
- Always empty now, because the stock-analysis page does not carry them: `price_target_high`, `price_target_low`, every `best_*` column, the dividend amounts and dates, `dividend_frequency`, `dividend_annualized_payout`, `dividend_payout_ratio`, the EPS and earnings-time columns, and every insider, hedge fund, retail investor, news and blogger column. They keep their positions in CSV.
- `tools/page_fixture.py` cuts a captured ticker page down to a small test fixture in the page's own syntax. The JSON fixtures of the old endpoint are removed.
- The saved copy of tipranks.com's robots.txt is the one served on 2026-11-30: `/class-action/` moved to `/news/class-action/`, the `hash`/`llf` rules became `/*?*hash=` and `/*?*llf=`, `/*?*ticker=`, `/_tr/serverFn/` and `/_tr/api/` were added, and the two `options-chain` rules were dropped. `/stocks/{ticker}/stock-analysis` is allowed.
- CI only: the offline-checks job runs on `ubuntu-24.04` instead of `ubuntu-latest`, which moved to Ubuntu 26.04, where `actions/setup-python` has no Python 3.9 build. 3.9 stays the supported floor.
- Docker: the image installs `libatomic1` before Playwright. Recent Playwright releases' Node driver needs it to run `playwright install` at all, and the slim base image does not ship it, so the image build failed.
- CI only: the scheduled canary now starts at 09:47 UTC (Mondays) instead of 07:23, so canaries that share one Scraping Browser profile no longer start at the same time and lock each other out.
- The saved copy of tipranks.com's robots.txt is the one served on 2026-10-20. The site dropped four `/news/...` Disallow lines, anchored its two query-string rules at `/` (`/*?*s=`, `/*?*id=`), and added `/*?hash=` and `/*?llf=`. The two paths this scraper requests, `/stocks/{ticker}/stock-analysis` and its `payload.json`, have no query string and are allowed under both versions. The canary compares this copy with the live file, and it failed on the change.

### Fixed

- `--scraper-api-cdp` accepts the Browser API endpoint as the 2Captcha dashboard gives it, `ws://{login}-country-{cc}-pid-{profileId}:{password}@cb.2captcha.com:9222`. It required a `-zone-scraping_browser` segment in the login and exited **2** ("not a 2Captcha Scraping Browser endpoint") on the dashboard's format. Now only the `-country-` and `-pid-` segments are rewritten and the rest of the login is kept; a login without a country gets one before `-pid-`. `.env.example` and the `env_config.py` note show the dashboard's format.
- **A proxy's login is no longer printed in logs.** `ProxyEntry.masked()` showed a proxy as `login=***@host:port`, hiding the password but not the login, which for a 2Captcha proxy names the account. Logs that print the proxy in use, the canary's included, now show `***:***@host:port`. Seen 2026-12-02 in this family's public canary logs.
- A 404 or 400 is "ticker not found" only when it is the site's own not-found page for that ticker (its page state marks the ticker's route `notFound`). Any other answer without the ticker's data, such as `payload.json`'s `{"data":null,"error":"not found"}`, is a parser failure: the ticker is listed under `parser_failed_tickers`, and a run with no rows exits **5** (status `parser_failed`) instead of **4**. On 2026-11-27 the live canary got exit 4, `rating_count: 0`, for AAPL, MSFT and GOOGL this way.
- The pyppeteer and Selenium proxy meter counts only `http://` / `https://` requests and responses that came over the network. Chrome's own loads (the `chrome://` new-tab page, `data:`, `blob:`), cache hits (`requestServedFromCache`, `fromDiskCache`, `fromPrefetchCache`, `fromServiceWorker`) and Chrome's error page count nothing. A sibling repo's Selenium run had counted about 2.8 MB of new-tab scripts while its proxy carried about 6 KB. The pyppeteer block sent once the budget is spent now reaches the page's own event loop even when the budget runs out on another thread.

## [0.6.0] - 2026-10-20

### Added

- 35 new columns from the same `payload.json`, appended after the existing ones so CSV column positions do not move: the latest and next declared dividend (amount, ex-date, pay date, frequency, annualized payout, yield, payout ratio), last and next earnings (date, EPS, EPS estimate, time of day, revenue estimate), insider, hedge fund and TipRanks retail-investor activity (sentiment, 0-1 signal, net value / shares / portfolio change), and news and blogger sentiment. See README → "What it reads". Live on 2026-10-20 over the S&P 500: dividends for 414 of 503, earnings dates 502, hedge funds 502, insiders 268, news sentiment 491, bloggers 503; Selenium and pyppeteer gave the same values as Playwright.
- `sample_output.json` / `.csv` re-captured live (AAPL) with the new columns.

## [0.5.0] - 2026-10-20

### Added

- Dead-proxy failover. When the browser cannot get through its proxy at all (`ERR_PROXY_CONNECTION_FAILED` and the other `PROXY_DEAD_MARKERS`), every engine relaunches on the next proxy in `--proxy-file` and fetches the same ticker again, with a warning naming both proxies. Before, the run carried on with the dead proxy and ended in exit 5 without a word. With no other proxy left, the tickers fail as before (exit 5), but a warning now says why. Live on 2026-10-20: two dead proxies then a working one gave exit 0 on all three engines, including a switch to a password-protected proxy on Playwright and pyppeteer.
- Every other failed fetch prints `Could not fetch TICKER: <reason>` (first line only, credentials redacted) instead of failing silently.

## [0.4.2] - 2026-10-20

### Fixed

- Smart Score, consensus and analyst counts were missing for about one ticker in ten (55 of the S&P 500, e.g. ABNB, AXP, BKNG). The payload can list the ticker in its own "similar stocks" sidebar as a stub (name and price target only) before its full record, and the parser took the first match. It now takes the fullest matching record. Live re-run: Smart Score for 503 of 503, consensus for 500 (L, NWS and TPL have no analyst consensus on the site).

### Added

- README: rate-limit observations. The S&P 500 ran three times back to back from one IP, about 1,500 requests in 8 minutes: 503 of 503 each time, no 403/429.

## [0.4.1] - 2026-10-20

### Fixed

- pyppeteer on an Apple Silicon Mac no longer crashes without `--executable-path`: it finds Google Chrome or Chromium in `/Applications` or `~/Applications` and uses it instead of its bundled Chromium, which segfaults there. Other platforms and the Docker image still use the bundled browser; `--executable-path` still wins. Live on 2026-10-20: 4 of 4 tickers, exit 0, no flag.
- pyppeteer no longer prints `DeprecationWarning: There is no current event loop` on every run (Python 3.12+): it runs on a loop of its own.

### Changed

- `--tickers-file` skips `#` comments, whole-line (like `--proxy-file`) or after a ticker (`MSFT  # Microsoft`). A file holding only comments is bad usage (exit 2), the same as an empty one. All three engines share one reader, `tipranks_parser.read_tickers_file`.

## [0.4.0] - 2026-10-19

> **Behaviour change.** Every browser engine now navigates straight to
> `/stocks/{ticker}/stock-analysis/payload.json` instead of opening the
> ticker page and fetching the payload from inside it. Rows, columns and
> exit codes are unchanged; `source_url` still names the ticker page.

### Fixed

- Local runs were blocked (exit 3). Cloudflare answers the ticker page with a 403 challenge ("Just a moment…"), which this repo cannot solve: it is Cloudflare's own challenge page, not a Turnstile widget. Live on 2026-10-19 that happened from a home IP, a VPN and a residential proxy, with or without `--fingerprint` (which at best got the first ticker of a run). `payload.json` answered 200 from all three, so a plain local headless run now collects every ticker: 8 of 8 on Playwright, pyppeteer and Selenium from the same IP that was blocked before, and 30 of 30 in 11 s with Playwright. Also verified through an authenticated proxy, over `--cdp-endpoint`, with `--fingerprint`, Selenium `--headed` in a ru-RU locale, and the Docker image.
- Selenium reads "not found" from the site's own answer (`{"msg": "ticker not found"}`, a 400) instead of the ticker page's title.
- pyppeteer's crash when its bundled Chromium cannot start (Apple Silicon) now prints a hint to use `--executable-path`.

### Changed

- README no longer says `--fingerprint` gets local runs past Cloudflare: the 0.3.1 claim (3 of 3) did not hold up, later runs from the same IP were 0 of 3.

## [0.3.1] - 2026-10-19

Found in a full live test pass of all three engines against tipranks.com.

### Fixed

- `current_price` was weeks or months stale. It came from the payload's `quotes` block, which was last updated 2026-08-31 for AAPL and 2026-07-27 for NVDA (GME read 19.16 against a real 26.81), and was absent for MSFT, GME, LUV and BRK.B. It is now the most recent of `quotes`, `prices.daily` and the last entry of `stocks_extra[].prices.daily`, which is the price the site computes `price_target_upside` from: it matched for all of AAPL, NVDA, GME, LUV and BRK.B. `current_price_source` can now also be `daily` or `daily_history`.
- `--scraper-api-cdp` could never connect. It built the Scraping Browser login and password from the API key, which 2Captcha refuses ("401 Unauthorized Wrong user name format"); the Scraping Browser has its own credentials. It now takes them from `--cdp-endpoint` / `TIPRANKS_CDP_ENDPOINT` and exits 2 without one. Verified live.
- `--fingerprint` never applied a user agent: the live Fingerprint API returns it at `userAgent.userAgent`, not `userAgent.value`. Verified live; a profile without one now logs a warning.
- Every `--cdp-endpoint` run warned "Ignoring --fingerprint" although `--fingerprint` was not passed.
- pyppeteer could not use a proxy with a login and password: `page.authenticate()` relies on `Network.setRequestInterception`, which current Chrome no longer has. Proxy credentials are now answered through the CDP `Fetch` domain, only for the proxy's own challenge. Verified live.
- A Cloudflare challenge shown in another language (a ru-RU Chrome gets "Один момент…") was not recognised: Selenium reported exit 5 instead of 3 (blocked). The challenge's own `_cf_chl_opt` config is now a block marker too.
- A `socks5://` proxy with a login and password crashed Playwright; it is now a usage error (exit 2). A malformed proxy line is no longer echoed in the error, since it can carry a password.
- `smoke_test.py` no longer reads the developer's own `.env`: with a credentialed `TIPRANKS_CDP_ENDPOINT` there, five checks failed.

### Changed

- CI only: the whole canary, free and paid jobs alike, now runs weekly (Mondays 07:23 UTC) and on a manual dispatch; the daily schedule is removed.

## [0.3.0] - 2026-10-15

> **Behaviour changes.**
> - `--block-retries` now rejects a negative value with a usage error
>   (exit 2). Before, `-1` made no request at all and reported an empty
>   run (exit 4). `--scraper-api-timeout` outside 1-120 is rejected too.
> - A served payload whose stock list no longer yields the requested
>   ticker is a parser failure: the ticker counts as failed, a run of
>   nothing else exits 5 with status `parser_failed` (was exit 4,
>   "empty"), and a run with other rows exits 6. An empty stock list or a
>   real 404/400 is still "not found".
> - New output files get the mode the umask allows (0600 under umask 077,
>   0664 under 002) instead of a fixed 0644; an existing file keeps its
>   mode.
> - The daily canary now fails unless it collects real rows. Its live job
>   needs the `TIPRANKS_PROXY` or `TIPRANKS_CDP_ENDPOINT` repository
>   secret and fails with an error naming them when neither is set.
> - `diff_runs.py` exits 2 when it refuses to compare (missing sidecar,
>   incomplete run, checksum mismatch), instead of 1, which
>   `--fail-on-change` uses for "changes found".

### Fixed

- Paid captcha solves are capped at one per ticker in every engine. Before,
  the number of purchases grew with `--block-retries` (3 per blocked ticker
  at the default, 11 at `--block-retries 10`). The allowance is checked
  immediately before each purchase, retries do not reset it, and no solve
  is bought on the last attempt, where no retry would use the token.
- CSV output prefixes text cells starting with `=`, `+`, `-`, `@`, a tab
  or a line break with `'`, so site-provided text cannot run as a
  spreadsheet formula. Numbers and JSON output are unchanged. The sidecar
  records the count as `csv_cells_escaped` (a caller's own `extra_meta`
  still wins on a clash) and lists `parser_failed_tickers`.
- `.gitignore` covers every `.env*` copy (`.env.bak`, `.env.local`, ...)
  except `.env.example`, plus raw capture shapes; `.dockerignore` keeps
  them out of an image build context.
- The credential scan finds keys inside JSON-escaped fixtures and bare
  32-hex 2Captcha-key shapes, also reads ignored `.env.*` backups, skips
  any directory holding a `pyvenv.cfg` whatever its name, exempts files
  from specific rules only (no longer whole files), and fails when it read
  no files at all.
- Source comments, docstrings, help text and docs no longer cite private
  maintainer notes or compare this repo with other scrapers; the rules
  are stated directly. A suite check keeps such citations out.
- `run()` in each engine returns a fifth list, the parser-failed tickers.
- 2026-09-28: canary run #1 — its first fire ever, scheduled — hit a real block:
  TipRanks refused the scrape from GitHub Actions' own datacentre IP for
  all three test tickers (`exit=3, status=blocked`). The job failed
  (red badge), although `CONTRIBUTING.md` already
  promised the opposite: "a live-site block from a datacentre IP is a
  reported warning there, not a merge-blocking failure" — a promise the
  workflow itself never actually implemented.
- Fixed `canary.yml` to match what `CONTRIBUTING.md` already said: a
  crash or bad-usage exit (1/2) — a real bug in this repo — still fails
  the job. A block (exit 3) now prints a `::warning::` annotation and
  does NOT fail the job; `canary_out.json.meta.json` is still uploaded
  every run, so the actual outcome stays visible even on a green run.
  Zero-products/remote-api-error/partial (4/5/6) still fail the job —
  unlike a block, those can also mean this repo's own parser or wiring
  broke, not just an external condition, so they stay load-bearing.
- This changes what the canary badge means: green now means "ran without
  crashing", not "definitely collected real data" — `README.md` and
  `TESTING.md` updated to say so plainly, resolving the contradiction
  with `CONTRIBUTING.md` rather than picking a side silently.
- No proxy/anti-detection was added — this only changes whether a real,
  external, out-of-this-repo's-control block reaches the badge. Whether
  this repo should get a proxy so its own canary can see past this class
  of block is a separate, not-yet-decided question.

### Added

- **The full 2Captcha toolkit, ported from shein-scraper/g2-scraper**:
  `--proxy`/`--proxy-file`/`--proxy-shuffle`, `--cdp-endpoint`,
  `--fingerprint`/`--fp-tags`/`--fp-country`, `--twocaptcha-key`/
  `--captcha-api`/`--solve-captcha`/`--min-score`, and `--scraper-api`/
  `--scraper-api-timeout`/`--scraper-api-url`/`--scraper-api-cdp`/
  `--scraper-api-country`/`--scraper-api-profile-id`, identical across
  all three engines. New shared modules `env_config.py`,
  `proxy_pool.py`, `captcha_solver.py`, `fingerprint_client.py`,
  `scraper_api_client.py`, and a new `.env.example`.
  **Why, stated plainly**: unlike every other family member, this repo
  shipped 0.1.0-0.2.1 with zero 2Captcha products — the ticker forecast
  page is free, public, unauthenticated data, and no block had ever been
  observed. A pre-release audit (see 0.2.0's own canary-tightening entry)
  then hit a real one: an HTTP 403 Cloudflare "Just a moment..." JS
  challenge, carrying a `__cf_chl_rt_tk` URL token, fired after an
  earlier successful run in the same session (a behavior/volume-
  triggered challenge, not a flat rate limit). `tipranks_parser.py` now
  exposes this as two confirmed markers, `BLOCK_BODY_MARKERS`/
  `BLOCK_URL_MARKERS`, checked by every engine's fetch function and its
  `--scraper-api` path.
  **What this addition is NOT**: a confirmed CAPTCHA fix. No Cloudflare
  Turnstile or other known solvable captcha widget script has ever
  been found in any capture from this site — see `captcha_solver.py`'s
  module docstring for the honesty caveat this carries. `--proxy` and
  `--cdp-endpoint` (a fresh exit IP / a managed device identity) are
  this repo's own evidence-backed mitigations; the captcha-detection/
  solving plumbing is family-standard code that may simply find nothing
  to solve here, and is shipped anyway for parity and in case that
  changes.
  **`--scraper-api`'s own divergence from shein-scraper/g2-scraper**:
  those siblings point the Scraper API at the rendered page and parse
  embedded state out of the HTML it returns. This repo's parser instead
  needs the same-origin `stock-analysis/payload.json` JSON endpoint,
  normally fetched via an in-page, cookie-carrying `fetch()` call — the
  Scraper API can't run arbitrary page JS and hand back the result, so
  `--scraper-api` here fetches `payload.json` directly instead. Whether
  that endpoint answers a fresh, cookie-less request the same way it
  answers the in-page authenticated fetch is a genuinely untested
  assumption, stated plainly in `_fetch_one_via_scraper_api()`'s own
  docstring — confirm live before relying on it (TESTING.md).
  **Selenium's own standing limits apply here too**:
  `--cdp-endpoint` is refused outright (`EXIT_BAD_USAGE`) when it carries
  credentials (chromedriver cannot authenticate a remote CDP session);
  `--proxy` credentials are stripped before reaching Chrome's
  `--proxy-server`, with a warning, not silently dropped.
  **Scoping decision, stated plainly**: unlike shein-scraper/g2-scraper
  (which rotate to a fresh proxy per scroll round), this repo picks ONE
  proxy for the whole run and does not rotate mid-run — a per-ticker JSON
  fetch loop doesn't carry the volume that rotation was built for, and
  the added complexity has no evidence yet that it's needed here.
- `requests` is now a real dependency (`requirements.txt`) — 2Captcha's
  API and the Scraper API both need it. `python-dotenv` stays optional
  (`env_config.py` falls back to a small hand-rolled `.env` parser).
- 18 new `smoke_test.py` checks (30 → 48): `env_config.ENV_KEYS` against
  `.env.example` in both directions, placeholder/precedence behavior,
  proxy parsing/masking/redaction, `scraper_api_client` key/override
  handling, `--scraper-api-cdp` requiring `--scraper-api` (structural and
  behavioral, via a faked `TwoCaptchaClient.scrape_url` across all three
  engines), confirmation that `--scraper-api` fetches `payload.json` (not
  the rendered page), a real-fixture round-trip through `--scraper-api`
  to `EXIT_OK`, a Cloudflare-marker body correctly reaching
  `EXIT_BLOCKED` via `--scraper-api`, `_maybe_solve_captcha`'s no-op
  contract, `--block-retries`, Selenium's credentialed-`--cdp-endpoint`
  refusal, and the block-marker helpers themselves.
- Credential scanner (`.github/ci_checks.py`) upgraded from "no real
  credential model" to the same one shein-scraper/g2-scraper use,
  including their two already-fixed false-positive classes (an
  unanchored `openai_key` pattern; a Python type-hint token like
  `api_key: Optional[str]` colliding with the unquoted secret-assignment
  pattern) ported in rather than rediscovered here.

## [0.2.1] - 2026-09-27

### Fixed

- **Docker image was broken**: this was the first time `docker build`
  had ever actually been run (previously only checked statically by
  `smoke_test.py`), and CI's own `docker` job failed immediately. Two
  causes, both in the Dockerfile's `COPY` list: `diff_runs.py` had never
  been copied into the image at all, so its own two tests failed with
  `ModuleNotFoundError` inside the build; separately, a new smoke-test
  check (added in 0.2.0) read `pyproject.toml`/`CHANGELOG.md` to cross-
  check the version against the changelog, but neither file is ever
  `COPY`'d into the image (deliberately — they're contributor metadata,
  not something the shipped image needs), so it failed with a bare
  `FileNotFoundError` instead of skipping. `diff_runs.py` is now in the
  `COPY` list (it's shipped, family-shared functionality, not
  test-only); the version/changelog check now skips cleanly
  when either file is absent, the same way the credential-scanner check
  already did.

## [0.2.0] - 2026-09-27

### Added

- `--executable-path` flag on all three engines, to launch an
  already-installed Chrome/Chromium instead of an engine's own
  bundled-browser download.
- A real 403/429 check in each engine's fetch function, classified as
  `"blocked"` — previously indistinguishable from any other remote
  error.

### Fixed

- **Exit-code contract bug**: all three engines were calling
  `finish_run(blocked=False, remote_api_error=False)` unconditionally,
  regardless of what actually happened. This made `EXIT_BLOCKED` (3) and
  `EXIT_REMOTE_API_ERROR` (5) both dead code paths — named in the
  contract but never reachable — and meant a total network outage (every
  ticker fails, none complete) was silently reported as `EXIT_ZERO_
  PRODUCTS` (4), identical to the site legitimately returning nothing.
  `output_writer.finish_run()` now auto-derives `remote_api_error` from
  `tickers_completed`/`failed_tickers` (the same way it already derived
  `partial`), suppressed when the caller signals `blocked=True` instead,
  so a total block correctly surfaces as `3` rather than `5`. All three
  engines now pass a real `blocked` flag, computed from the new 403/429
  check above. `smoke_test.py` gained three regression checks: total
  failure → `5`, all-blocked → `3`, and a genuine partial run is
  confirmed to still reach `6` and isn't swallowed by either fix.
- Puppeteer engine: confirmed live on a real Apple Silicon Mac that
  pyppeteer's own bundled Chromium (pinned revision 117.0.5938.0)
  segfaults on an actual headless run, even though it answers
  `--version` fine — Playwright's and Selenium's own downloads were
  unaffected on the same machine. `--executable-path` pointed at a
  working system Chrome is the fix; documented in
  `puppeteer_scraper.py`'s module docstring.
- **Playwright engine caught a real navigation failure as a crash**:
  `fetch_one()` only caught `PlaywrightTimeoutError` around `page.goto()`,
  so any other navigation failure (DNS, connection refused, a broken
  proxy/tunnel) propagated up as `EXIT_CRASH` (1) instead of `EXIT_
  REMOTE_API_ERROR` (5), although a network failure is not a crash. Selenium and Puppeteer
  already caught navigation failures broadly; Playwright now matches them.
- Reject unsafe ticker path/query input before URL construction
  (`tipranks_parser.normalize_ticker()`); trim and canonicalize valid
  ticker symbols consistently across all engines.
- Malformed or unexpected payload shapes (a non-dict `analystRatings`,
  a `quotes` list instead of an object, a schema-drifted record) now
  degrade a single ticker to `remote_api_error` instead of crashing the
  whole run; `find_ticker_record`/`_extract_scope`/`parse_payload` type-
  check every optional structure before reading it.
- Atomically replace output and sidecar files (write to a temp file,
  `fsync`, `os.replace`), record an output SHA-256 in every new sidecar,
  and have `diff_runs.py` refuse an output/sidecar pair whose checksum
  doesn't match (a sign the previous write was interrupted).
- Credential scanner (`.github/ci_checks.py`): `SECRET_ASSIGNMENT` only
  matched a quoted value: `TOKEN="..."`. An unquoted assignment (as it'd
  appear in a shell env or a YAML `env:` block) went undetected. Now
  matches both forms.
- Live canary (`.github/workflows/canary.yml`): now fails the job on any
  non-`complete` outcome (blocked, remote error, partial, zero ratings)
  instead of only warning, so a green badge means real data was actually
  collected, not just that the CLI didn't crash. It also fetches
  `https://www.tipranks.com/robots.txt` at run time and fails if the
  parsed Allow/Disallow rules no longer match the captured copy
  (`tipranks_parser._robots_rules` is now the public
  `parse_robots_rules(text)` so the canary can reuse it against live
  text). **This tightening follows a real block observed in a
  pre-release audit: an HTTP 403 Cloudflare JS challenge ("Just a
  moment...") on the page navigation, in a local headless Playwright
  run, after an earlier run from the same environment had already
  completed successfully — see `tipranks_parser.py`'s module
  docstring.**
- `smoke_test.py`: stopped writing generated output into the repo's own
  working tree (temp dirs instead); added coverage for ticker
  normalization, malformed-payload tolerance, the checksum/sidecar
  check, a mixed blocked+network-error precedence case, the Playwright
  navigation-error fix above, and both credential-assignment forms.

## [0.1.0] - 2026-09-27

First tagged release. Three engines (Playwright primary, Selenium and
Puppeteer for parity), one output contract, no credentials of any kind —
the ticker forecast page is free, public data.

### Added

- Three engines for tipranks.com — `playwright_scraper.py` (primary),
  `selenium_scraper.py` and `puppeteer_scraper.py` — scrape a stock
  ticker's forecast-page snapshot from
  `https://www.tipranks.com/stocks/{ticker}/stock-analysis`, with an
  identical CLI flag set, exit codes, and `TickerRating` schema across
  all three. Data comes from the page's own same-origin
  `stock-analysis/payload.json` endpoint (a real, confirmed JSON API),
  never DOM/CSS scraping.
- `TickerRating` schema: Smart Score, the "all analysts" consensus
  (Buy/Hold/Sell counts, consensus label, price target average/high/low/
  upside), the "best performing analysts" subset of the same fields, and
  a best-effort current price. Every field is independently optional —
  some real tickers carry a price target with no consensus breakdown, or
  no analyst data at all.
- robots.txt honoured: `tipranks_parser.is_allowed()` re-derives its
  answer from a captured copy of the real robots.txt text at runtime
  (longest-match-wins), not a hardcoded conclusion.
- JSON and CSV output with a documented schema, a `.meta.json` sidecar on
  every completed/partial run, and the family exit-code contract (`0`
  complete, `1` crash, `2` bad usage, `3` blocked, `4` zero results, `5`
  remote API error, `6` partial). A failed or empty run writes neither
  file, so it can never overwrite a previous good result.
- `diff_runs.py` for comparing two completed runs (added / removed /
  rating changed / price target changed / smart score changed).
- Offline test suite (`smoke_test.py`, no engine driver required). CI
  runs it on two Python versions plus one `engine-smoke` job per engine,
  builds and exercises the Docker image, and ships a daily `canary`
  workflow against the live site — needing no secret to run, since this
  site's data is free and public.
- Docs: `README.md`, `TESTING.md`, `CONTRIBUTING.md`, `SECURITY.md`,
  `CODE_OF_CONDUCT.md`, `landing.md`/`landing.html`, and
  `sample_output.json`/`sample_output.csv` (real captured AAPL data).

### Known limitations

- One-page scope: only the ticker forecast page. No screener/stock-list
  pages, no insider-trading pages, no hedge fund activity pages — all
  real sections of the same site, deliberately out of scope.
- `enumId` 1 (presumably `"strongSell"`) was never observed live in this
  project's research; the parser reads the site's own label string
  directly rather than hardcoding a table that would have to guess it.
- No `local_e2e_test.py` — a single ticker fetch has no
  pagination/proxy-rotation control-flow state to reproduce a bug class
  against (see `TESTING.md`).
- Untested: non-USD tickers, and a `-` in a ticker symbol (a `.`, e.g.
  `BRK.B`, is confirmed live).

[Unreleased]: https://github.com/2scraper/tipranks-scraper/compare/v0.6.0...HEAD
[0.6.0]: https://github.com/2scraper/tipranks-scraper/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/2scraper/tipranks-scraper/compare/v0.4.2...v0.5.0
[0.4.2]: https://github.com/2scraper/tipranks-scraper/compare/v0.4.1...v0.4.2
[0.4.1]: https://github.com/2scraper/tipranks-scraper/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/2scraper/tipranks-scraper/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/2scraper/tipranks-scraper/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/2scraper/tipranks-scraper/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/2scraper/tipranks-scraper/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/2scraper/tipranks-scraper/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/2scraper/tipranks-scraper/releases/tag/v0.1.0
