#!/usr/bin/env python3
"""Fetch recent company news from Finnhub and print it as JSON.

Uses only the Python standard library. Needs FINNHUB_API_KEY set
(free key: https://finnhub.io/register).

Examples:
    python fetch_news.py NVDA
    python fetch_news.py NVDA AMD --days 3 --limit 15
    python fetch_news.py TSM --no-summary

Output (stdout), one object per ticker:
    {"tickers": [{"ticker": "NVDA", "company": {...}, "articles": [...]}]}
Errors go to stderr as {"error": "..."} with a non-zero exit code.
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

BASE_URL = "https://finnhub.io/api/v1"
MAX_SUMMARY_CHARS = 600   # keeps output small; the agent reads every character
MAX_DAYS = 30
MAX_LIMIT = 50


def fail(message, code=1):
    print(json.dumps({"error": message}), file=sys.stderr)
    sys.exit(code)


def get(path, params, api_key, retries=2):
    """GET a Finnhub endpoint and return the parsed JSON."""
    url = f"{BASE_URL}{path}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"X-Finnhub-Token": api_key})
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return json.load(response)
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < retries:   # free tier: 60 calls/minute
                time.sleep(5 * (attempt + 1))
                continue
            if e.code in (401, 403):
                fail("Finnhub rejected the API key. Check FINNHUB_API_KEY.")
            if e.code == 429:
                fail("Finnhub rate limit reached (60 calls/minute on the free plan). Try again in a minute.")
            fail(f"Finnhub returned HTTP {e.code} for {path}.")
        except urllib.error.URLError as e:
            fail(f"Could not reach Finnhub: {e.reason}")


def company_profile(ticker, api_key):
    """Name, country, exchange and industry, or None if Finnhub doesn't know the ticker."""
    profile = get("/stock/profile2", {"symbol": ticker}, api_key)
    if not profile.get("name"):
        return None
    return {
        "name": profile["name"],
        "country": profile.get("country"),
        "exchange": profile.get("exchange"),
        "industry": profile.get("finnhubIndustry"),
    }


def company_news(ticker, days, limit, with_summary, api_key):
    """The ticker's newest articles, deduplicated on URL, newest first."""
    today = date.today()
    raw = get(
        "/company-news",
        {"symbol": ticker, "from": (today - timedelta(days=days)).isoformat(), "to": today.isoformat()},
        api_key,
    )
    seen, articles = set(), []
    for item in sorted(raw, key=lambda a: a.get("datetime", 0), reverse=True):
        url = item.get("url")
        if not url or url in seen:
            continue
        seen.add(url)
        article = {
            "headline": item.get("headline", "").strip(),
            "source": item.get("source"),
            "published": datetime.fromtimestamp(item.get("datetime", 0), tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "related_tickers": [t.strip() for t in item.get("related", "").split(",") if t.strip()],
            "url": url,
        }
        if with_summary:
            summary = (item.get("summary") or "").strip()
            article["summary"] = summary[:MAX_SUMMARY_CHARS] + ("..." if len(summary) > MAX_SUMMARY_CHARS else "")
        articles.append(article)
        if len(articles) >= limit:
            break
    return articles


def main():
    parser = argparse.ArgumentParser(description="Fetch recent company news from Finnhub as JSON.")
    parser.add_argument("tickers", nargs="+", help="US stock tickers, e.g. NVDA AMD")
    parser.add_argument("--days", type=int, default=7, help=f"How many days back to look (1-{MAX_DAYS}, default 7)")
    parser.add_argument("--limit", type=int, default=20, help=f"Max articles per ticker (1-{MAX_LIMIT}, default 20)")
    parser.add_argument("--no-summary", action="store_true", help="Leave out summaries to keep output short")
    args = parser.parse_args()

    api_key = os.environ.get("FINNHUB_API_KEY", "").strip()
    if not api_key:
        fail("FINNHUB_API_KEY is not set. Get a free key at https://finnhub.io/register and set it as an environment variable.")

    days = max(1, min(args.days, MAX_DAYS))
    limit = max(1, min(args.limit, MAX_LIMIT))

    results = []
    for raw_ticker in args.tickers:
        ticker = raw_ticker.strip().upper()
        profile = company_profile(ticker, api_key)
        if profile is None:
            results.append({"ticker": ticker, "company": None, "articles": [],
                            "note": "Finnhub has no listed company for this ticker."})
            continue
        articles = company_news(ticker, days, limit, not args.no_summary, api_key)
        results.append({"ticker": ticker, "company": profile, "days": days, "articles": articles})

    print(json.dumps({"tickers": results}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
