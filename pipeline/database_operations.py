import sqlite3 as sql
from pathlib import Path

import requests

from pipeline import fetch_news

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_ROOT / "db" / "news.db"
SCHEMA_PATH = PROJECT_ROOT / "db_schema" / "schema.sql"

# Columns added to companies after the table was first created
COMPANY_PROFILE_COLUMNS = ("country", "exchange", "industry")

# One relevance column per model on article_company
RELEVANCE_COLUMNS = ("relevance_jeff", "relevance_qwen")

def init_db():
    conn = sql.connect(DB_PATH)
    conn.row_factory = sql.Row
    conn.execute("PRAGMA foreign_keys = ON")

    with open(SCHEMA_PATH) as f:
        schema = f.read()
        conn.executescript(schema)

    add_missing_company_columns(conn)
    add_missing_relevance_columns(conn)
    add_missing_impact_columns(conn)
    conn.commit()
    return conn

# fetches extra information about a company if it is not currently saved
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

def add_missing_relevance_columns(conn):
    """Add the per-model relevance columns to an older article_company table."""
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(article_company)")}
    for column in RELEVANCE_COLUMNS:
        if column not in existing:
            # The column name comes from the constant above, never from outside input
            conn.execute(f"ALTER TABLE article_company ADD COLUMN {column} REAL")

def add_missing_impact_columns(conn):
    """Add the impact columns to older tables: article_company.impact and
    articles.impact_scored_at (when the impact step analysed the article)."""
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(article_company)")}
    if "impact" not in existing:
        conn.execute("ALTER TABLE article_company ADD COLUMN impact REAL")
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(articles)")}
    if "impact_scored_at" not in existing:
        conn.execute("ALTER TABLE articles ADD COLUMN impact_scored_at INTEGER")

# Inserts a single article into the db
def insert_article(conn, article):
    cur = conn.execute(
        "INSERT OR IGNORE INTO articles (finnhub_id, url, headline, summary, source, published_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (article.get("id"), article["url"], article["headline"], article["summary"],
         article.get("source"), article["datetime"]),
    )
    return cur.rowcount  # 1 = new article, 0 = already stored (ignored)


def store_article_companies(conn, article):
    is_new = insert_article(conn, article)
    article_id = get_article_id(conn, article["url"])

    for company_ticker in related_to_ticker_list(article.get("related")):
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
            new_count += store_article_companies(conn, article)
    return new_count

# Tickers whose profile we already tried to fetch during this run, so a ticker
# Finnhub has no profile for costs one call per run, not one per article.
# ESSENTIALLY: prevents tickers which Finnhub doesnt know about to constantly be called.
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

# Words that say nothing about which company it is. Without this list, "Bank of
# America" would match "Bank of New York Mellon" on "bank".
NAME_FILLER_WORDS = {
    "inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited",
    "plc", "pbc", "llc", "lp", "sa", "nv", "ag", "se", "spa", "the", "and", "of",
    "holdings", "holding", "group", "class", "adr", "international", "global",
    "technologies", "technology", "systems", "industries", "bank", "financial",
}


def _name_words(name):
    """The words of a company name that identify it, lowercased, punctuation removed."""
    cleaned = "".join(ch if ch.isalnum() else " " for ch in name.lower())
    return [w for w in cleaned.split() if w not in NAME_FILLER_WORDS]


def names_match(llm_name, finnhub_name):
    """Loose check that two names mean the same company: "Nvidia" vs "NVIDIA Corp",
    "IBM" vs "International Business Machines Corp". Meant to catch a wrong
    ticker (ANTH = Anthera Pharmaceuticals, not Anthropic), not small spelling
    differences, so it errs on the side of a match."""
    llm_words, finnhub_words = _name_words(llm_name), _name_words(finnhub_name)
    if not llm_words or not finnhub_words:
        return True  # nothing left to compare, e.g. a name that was only "Inc"
    if set(llm_words) & set(finnhub_words):
        return True
    # Initials, either way round: "IBM" vs "International Business Machines".
    # Initials use every word, filler included ("International" counts).
    def initials(name):
        return "".join(w[0] for w in "".join(c if c.isalnum() else " " for c in name.lower()).split())
    return "".join(llm_words) in initials(finnhub_name) or "".join(finnhub_words) in initials(llm_name)


def get_or_add_listed_company(conn, ticker, expected_name=None):
    """The company's id, adding it first if it's new and Finnhub knows the ticker.

    Unlike get_or_create_company, a ticker Finnhub has no profile for is never
    added, so a made-up or private-company ticker from the LLM can't get in.
    With expected_name (the name the LLM gave), a new ticker whose Finnhub name
    doesn't match is also refused: the ticker exists, but it's another company.
    Returns None for those. Doesn't commit: runs in the caller's transaction.
    """
    row = conn.execute("SELECT id FROM companies WHERE ticker = ?", (ticker,)).fetchone()
    if row:
        return row["id"]

    try:
        profile = fetch_news.get_company_profile(ticker)
    except requests.RequestException as e:
        print(f"Could not check {ticker} on Finnhub: {e}")
        return None
    if profile is None:
        return None
    if expected_name and not names_match(expected_name, profile["name"]):
        print(f"Not adding {ticker}: the LLM meant {expected_name!r}, "
              f"but on Finnhub {ticker} is {profile['name']!r}")
        return None

    cur = conn.execute(
        "INSERT INTO companies (ticker, company_name, country, exchange, industry) VALUES (?, ?, ?, ?, ?)",
        (ticker, profile["name"], profile["country"], profile["exchange"], profile["industry"]),
    )
    print(f"Added {ticker}: {profile['name']} ({profile['industry']}, {profile['country']})")
    return cur.lastrowid

def get_article_id(conn, url):
    return conn.execute("SELECT id FROM articles WHERE url = ?", (url,)).fetchone()["id"]

def get_article(conn, article_id):
    return conn.execute("SELECT * FROM articles WHERE id = ?", (article_id,)).fetchone()

def get_companies(conn):
    return [row[0] for row in conn.execute("SELECT ticker FROM companies ORDER BY ticker")]

def related_to_ticker_list(related):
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
