from datetime import datetime, timezone, date, timedelta
import time
import requests
import os

from pipeline.config import TICKERS, FETCH

API_KEY = os.environ["FINNHUB_API_KEY"]
BASE_URL = "https://finnhub.io/api/v1"
DEFAULT_PREVIOUS_DAYS = FETCH["previous_days"]

def get_general_news(category="general"):
    response = requests.get(
        f"{BASE_URL}/news",
        headers={"X-Finnhub-Token": API_KEY},  # the key goes here
        params={"category": category},         # becomes ?category=general
        timeout=10,
    )
    response.raise_for_status()  # raises an error on 401/403/429 instead of continuing silently
    return response.json()

def get_company_news(ticker="NVDA", from_date=None, to_date=None):
    if to_date is None:
        to_date = date.today().isoformat()
    if from_date is None:
        from_date = (date.today() - timedelta(days=100)).isoformat()

    response = requests.get(
        f"{BASE_URL}/company-news",
        headers={"X-Finnhub-Token": API_KEY},  # the key goes here
        params={"symbol": ticker, "from": from_date, "to": to_date},
        timeout=10,
    )
    response.raise_for_status()  # raises an error on 401/403/429 instead of continuing silently
    return response.json()

def get_company_profile(ticker):
    """Company details from Finnhub's /stock/profile2 (free tier).

    Returns a dict with name, country, exchange and industry, or None when
    Finnhub has no profile for the ticker (it answers {} for ETFs, typos and
    delisted stocks, with a 200 status rather than an error).
    """
    response = requests.get(
        f"{BASE_URL}/stock/profile2",
        headers={"X-Finnhub-Token": API_KEY},
        params={"symbol": ticker},
        timeout=10,
    )
    response.raise_for_status()
    profile = response.json()

    if not profile.get("name"):
        return None
    return {
        "name": profile["name"],
        "country": profile.get("country"),
        "exchange": profile.get("exchange"),
        "industry": profile.get("finnhubIndustry"),
    }

def get_multiple_companies(tickers=None, from_date=None, to_date=None, previous_days=None):
    """Fetch company news for several tickers, deduplicated on URL.

    The window ends at to_date (default: today). It starts at from_date if
    you give one; otherwise it goes back previous_days from to_date
    (default: DEFAULT_PREVIOUS_DAYS).
    """
    if tickers is None:
        tickers = TICKERS
    if previous_days is None:
        previous_days = DEFAULT_PREVIOUS_DAYS
    if to_date is None:
        to_date = date.today().isoformat()
    if from_date is None:
        end = date.fromisoformat(to_date)
        from_date = (end - timedelta(days=previous_days)).isoformat()

    tickers_amount = len(tickers)
    articles = []

    for ticker in tickers:
        ticker_articles = get_company_news(ticker, from_date, to_date)
        articles.extend(ticker_articles)

        if tickers_amount >= 60:
            time.sleep(1)

    # Deduplicate on URL. When the same article came back for several tickers,
    # keep one copy and merge its tickers into a single "related" list.
    unique_articles = {}  # url -> article
    for article in articles:
        url = article["url"]

        # Finnhub gives "related" as a string, e.g. "NVDA" (sometimes comma-separated)
        related = [t.strip() for t in article.get("related", "").split(",") if t.strip()]

        if url not in unique_articles:
            article["related"] = related
            unique_articles[url] = article
        else:
            merged = unique_articles[url]["related"]
            for t in related:
                if t not in merged:
                    merged.append(t)

    return list(unique_articles.values())

def main():
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    articles = get_multiple_companies(from_date=yesterday)

    print(f"{len(articles)} unique articles\n")
    for article in articles[:20]:
        dt = datetime.fromtimestamp(article["datetime"], tz=timezone.utc)
        tickers = ", ".join(article["related"])
        print(f"{dt:%Y-%m-%d %H:%M} | {tickers:<15} | {article['source']:<12} | {article['headline']}")


if __name__ == "__main__":
    main()