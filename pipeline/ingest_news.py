from datetime import date, timedelta
import time
import requests
from pipeline import fetch_news
from pipeline import database_operations as db_ops
from pipeline.config import TICKERS, INGEST

DEFAULT_TICKERS = TICKERS

# Finnhub's free tier allows 60 calls a minute. Pausing a bit over a second
# between calls keeps us under that no matter how many tickers or days we do.
SECONDS_BETWEEN_CALLS = INGEST["seconds_between_calls"]
MAX_RETRIES = INGEST["max_retries"]


def fetch_day(ticker, day):
    """Fetch one ticker's news for a single day, retrying if we get rate limited.

    We ask for one day at a time because Finnhub returns at most ~250 articles
    per call (newest first). A multi-day request silently drops the older ones.
    """
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            return fetch_news.get_company_news(ticker, day.isoformat(), day.isoformat())
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code == 429 and attempt < MAX_RETRIES:
                wait = 30 * attempt
                print(f"  rate limited, waiting {wait}s before retrying")
                time.sleep(wait)
            else:
                raise


def backfill(tickers=None, days=INGEST["days"]):
    """Fill the database with the past `days` days of news for each ticker.

    Covers today and the `days` days before it. Each ticker-day is saved in its
    own transaction, so if it crashes halfway, everything stored so far is
    kept, and re-running it is safe: articles already in the database are skipped.
    """
    if tickers is None:
        tickers = DEFAULT_TICKERS

    for ticker in tickers:
        if fetch_news.get_company_profile(ticker) is None:
            raise ValueError(f"Finnhub has no profile for {ticker}; check the tickers in config/defaults.json")

    today = date.today()
    start = today - timedelta(days=days)
    conn = db_ops.init_db()

    total_fetched = 0
    total_new = 0
    try:
        for ticker in tickers:
            ticker_new = 0
            day = start
            while day <= today:
                articles = fetch_day(ticker, day)

                # Finnhub normally sets "related" to the ticker we asked for,
                # but make sure every article gets linked to it anyway.
                for article in articles:
                    if not article.get("related"):
                        article["related"] = ticker

                new = db_ops.store_articles(conn, articles)
                total_fetched += len(articles)
                ticker_new += new

                if len(articles) >= 250:
                    print(f"  {ticker} {day}: hit the 250 cap, some articles from that day may be missing")

                day += timedelta(days=1)
                time.sleep(SECONDS_BETWEEN_CALLS)

            total_new += ticker_new
            print(f"{ticker}: {ticker_new} new articles ({start} to {today})")
    finally:
        conn.close()

    print(f"Done: {total_fetched} fetched, {total_new} new stored")
    return total_new


if __name__ == "__main__":
    backfill()
