import sqlite3 as sql
from pathlib import Path

import requests

from pipeline import fetch_news

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_ROOT / "db" / "news.db"
SCHEMA_PATH = PROJECT_ROOT / "db_schema" / "schema.sql"

# Columns added to companies after the table was first created
COMPANY_PROFILE_COLUMNS = ("country", "exchange", "industry")

def init_db():
    conn = sql.connect(DB_PATH)
    conn.row_factory = sql.Row
    conn.execute("PRAGMA foreign_keys = ON")

    with open(SCHEMA_PATH) as f:
        schema = f.read()
        conn.executescript(schema)

    add_missing_company_columns(conn)
    conn.commit()
    return conn

def add_missing_company_columns(conn):
    """Add new companies columns to a database made with the older schema.

    CREATE TABLE IF NOT EXISTS skips a table that already exists, so new
    columns in schema.sql never reach it. ALTER TABLE adds them in place and
    keeps the existing rows.
    """
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(companies)")}
    for column in COMPANY_PROFILE_COLUMNS:
        if column not in existing:
            # The column name comes from the constant above, never from outside input
            conn.execute(f"ALTER TABLE companies ADD COLUMN {column} TEXT")

def insert_article(conn, article):
    cur = conn.execute(
        "INSERT OR IGNORE INTO articles (finnhub_id, url, headline, summary, source, published_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (article.get("id"), article["url"], article["headline"], article["summary"],
         article.get("source"), article["datetime"]),
    )
    return cur.rowcount  # 1 = new article, 0 = already stored (ignored)

def to_ticker_list(related):
    """Turn Finnhub's "related" into a list of tickers.

    get_company_news gives a string ("NVDA" or "NVDA,AAPL"),
    get_multiple_companies gives a list already. Looping over a bare
    string would loop over its letters, so always convert first.
    """
    if not related:
        return []
    if isinstance(related, str):
        related = related.split(",")
    return [t.strip() for t in related if t.strip()]

def store_article(conn, article):
    is_new = insert_article(conn, article)
    article_id = get_article_id(conn, article["url"])

    for company_ticker in to_ticker_list(article.get("related")):
        company_id = get_or_create_company(conn, company_ticker)
        conn.execute(
            "INSERT OR IGNORE INTO article_company (company_id, article_id) VALUES (?, ?)",
            (company_id, article_id),
        )

    return is_new

def store_articles(conn, articles):
    """Store a batch in one transaction. Returns how many articles were new."""
    new_count = 0
    with conn:
        for article in articles:
            new_count += store_article(conn, article)
    return new_count

def get_company_articles(conn, ticker):
    company_id = get_or_create_company(conn, ticker)
    return conn.execute("SELECT article_id FROM articles WHERE company_id = ?", (company_id,)).fetchall()["article_id"]


# Tickers whose profile we already tried to fetch during this run, so a ticker
# Finnhub has no profile for costs one call per run, not one per article.
_profile_attempted = set()

def get_or_create_company(conn, ticker):
    conn.execute("INSERT OR IGNORE INTO companies (ticker) VALUES (?)",(ticker,))
    row = conn.execute("SELECT id, company_name FROM companies WHERE ticker = ?", (ticker,)).fetchone()

    # A new company has no name yet, and neither do ones stored before profiles
    # existed (or whose lookup failed last run). Fill those in from Finnhub.
    if row["company_name"] is None and ticker not in _profile_attempted:
        _profile_attempted.add(ticker)
        fill_company_profile(conn, ticker)

    return row['id']

def fill_company_profile(conn, ticker):
    """Look up a company's name, country, exchange and industry on Finnhub.

    Doesn't commit: it runs inside the caller's transaction (store_articles).
    A failed lookup only prints a message, so one bad ticker never rolls back
    a whole batch of articles. It's tried again on the next run.
    """
    try:
        profile = fetch_news.get_company_profile(ticker)
    except requests.RequestException as e:
        print(f"Could not fetch the profile for {ticker}: {e}")
        return
    if profile is None:
        print(f"Finnhub has no profile for {ticker}; its details stay empty")
        return

    conn.execute(
        "UPDATE companies SET company_name = ?, country = ?, exchange = ?, industry = ? "
        "WHERE ticker = ?",
        (profile["name"], profile["country"], profile["exchange"], profile["industry"], ticker),
    )
    print(f"{ticker}: {profile['name']} ({profile['industry']}, {profile['country']})")

def get_article_id(conn, url):
    return conn.execute("SELECT id FROM articles WHERE url = ?", (url,)).fetchone()["id"]

def get_article(conn, article_id):
    return conn.execute("SELECT * FROM articles WHERE id = ?", (article_id,)).fetchone()

