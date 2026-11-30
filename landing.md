# TipRanks Scraper by 2scraper

**Open-source stock-ticker forecast scraper for tipranks.com — three engines, free public data, no login, no credentials required for a normal run.**

Pull a stock ticker's Smart Score, analyst consensus (Buy/Hold/Sell),
average price target, dividend yield and earnings dates straight into
JSON or CSV.

[**View source on GitHub →**](https://github.com/2scraper/tipranks-scraper)

---

## What you get

- Free, open-source scraper, one script per engine — **Playwright**
  (primary, local-first), **Selenium**, and **Puppeteer** (via
  pyppeteer), all producing the identical output schema and exit codes
- Reads the data the site's server embeds in the ticker page's HTML —
  not DOM/CSS scraping
- Smart Score, the all-analysts consensus, buy/hold/sell counts, average
  price target and upside, the last session's price, dividend yield, and
  the last and next earnings dates
- JSON and CSV export, with a documented `TickerRating` schema, atomic file
  replacement, and a checksummed `.meta.json` sidecar
- robots.txt honoured, re-checked from the real captured text at
  runtime rather than a hardcoded conclusion
- **No credentials required to start.** The default run is a plain
  local headless Chromium — no proxy, no API key, no `.env`. Since
  November 2026 Cloudflare challenges the page from datacentre IPs; the
  2Captcha Scraping Browser API (`--cdp-endpoint`) got through on
  2026-11-30
- **Opt-in 2Captcha toolkit**, added after a real block was observed:
  `--proxy`, `--cdp-endpoint` (the Scraping Browser API), `--fingerprint`,
  and `--scraper-api`/`--scraper-api-cdp` — same toolkit as this
  project's other 2scraper family members

## Honest about one thing

**Bot protection.** tipranks.com sits behind Fastly (caching) and
Cloudflare (a bot-management fingerprinting script loads on every page
view, and Google reCAPTCHA's script is present but never auto-rendered).
Neither challenged the original research session, but a later audit
observed a real one: an HTTP 403 Cloudflare JS challenge ("Just a
moment...") on the page navigation, in a local headless Playwright run,
after an earlier run had already completed successfully — behavior-
triggered, not a first-request block. The scraper reports that state as
exit 3 and the weekly live canary treats it as unavailable rather than
leaving a misleading green badge. No confirmed CAPTCHA widget has ever
been found on this site — `--proxy`/`--cdp-endpoint` are this project's
own evidence-backed mitigations for the block actually observed, not a
confirmed bypass. See `tipranks_parser.py`'s module docstring for the
full detail.

## Who this is for

Anyone tracking how a stock's analyst consensus or price target moves
over time, and anyone who wants TipRanks' ticker-page data in a script
rather than a browser tab.

## Get started

```bash
git clone https://github.com/2scraper/tipranks-scraper.git
cd tipranks-scraper
pip install -r requirements-playwright.txt && playwright install chromium

python3 playwright_scraper.py --ticker AAPL --ticker MSFT --format json --out results.json
```

Full setup and CLI reference in the [repository README](https://github.com/2scraper/tipranks-scraper#readme).

---

**Need it running at scale?**
[Talk to us →](https://2captcha.com/contact)
