import json
from concurrent.futures import ThreadPoolExecutor

import requests

from pipeline import database_operations as db_ops
from pipeline.config import RELEVANCE

OLLAMA_URL = RELEVANCE["ollama_url"]  # Ollama's local server
MODEL = RELEVANCE["model"]
WORKERS = RELEVANCE["workers"]        # requests sent to Ollama at the same time
SAVE_EVERY = RELEVANCE["save_every"]  # write scores to the DB every N articles

# Long summaries are cut to this many characters to keep each request fast.
MAX_SUMMARY_CHARS = RELEVANCE["max_summary_chars"]

# Ollama forces the reply to match this, so it's always valid JSON.
REPLY_SCHEMA = {
    "type": "object",
    "properties": {"relevance": {"type": "integer", "minimum": 0, "maximum": 10}},
    "required": ["relevance"],
}

PROMPT = """How relevant is this news article to {company}?

0  = not about the company at all
3  = mentions the company in passing, or is about its industry/competitors
7  = the company is one of the main subjects
10 = entirely about the company

Headline: {headline}
Summary: {summary}"""


def check_ollama():
    """Fail early with a clear message if Ollama isn't running or the model is missing."""
    try:
        tags = requests.get(f"{OLLAMA_URL}/api/tags", timeout=5).json()
    except requests.ConnectionError:
        raise RuntimeError(f"Ollama isn't running at {OLLAMA_URL}. Start the Ollama app and try again.")
    installed = [m["name"] for m in tags.get("models", [])]
    if MODEL not in installed:
        raise RuntimeError(f"Model {MODEL} isn't downloaded. Run: ollama pull {MODEL}")


def company_label(conn, ticker):
    """"Nvidia (NVDA)" when we know the name, so the model doesn't have to guess
    what a ticker means. Falls back to "the company with stock ticker NVDA"."""
    row = conn.execute("SELECT company_name FROM companies WHERE ticker = ?", (ticker,)).fetchone()
    if row and row["company_name"]:
        return f"{row['company_name']} ({ticker})"
    return f"the company with stock ticker {ticker}"


def fetch_company_articles(conn, company_ticker, rescore=False):
    """One company's articles: only unscored ones, or all of them if rescore=True."""
    query = """
        SELECT ac.article_id, ac.company_id, a.headline, a.summary
        FROM article_company ac
        JOIN articles a  ON a.id = ac.article_id
        JOIN companies c ON c.id = ac.company_id
        WHERE c.ticker = ?
    """
    if not rescore:
        query += " AND ac.relevance IS NULL"
    return conn.execute(query, (company_ticker,)).fetchall()


def score_article(company, article):
    """Ask the model for a 0-10 relevance score and return it as 0..1."""
    summary = (article["summary"] or "").strip()[:MAX_SUMMARY_CHARS] or "(no summary)"
    response = requests.post(
        f"{OLLAMA_URL}/api/chat",
        json={
            "model": MODEL,
            "messages": [{
                "role": "user",
                "content": PROMPT.format(company=company, headline=article["headline"], summary=summary),
            }],
            "format": REPLY_SCHEMA,
            "think": False,                 # qwen3 can reason first; not needed here and much slower
            "stream": False,
            "options": {"temperature": 0},  # same article -> same score
        },
        timeout=300,  # the first request also loads the model onto the GPU
    )
    response.raise_for_status()
    relevance = json.loads(response.json()["message"]["content"])["relevance"]
    return relevance / 10  # the database stores 0..1


def score_company_relevance(company_ticker, rescore=False):
    conn = db_ops.init_db()
    try:
        company = company_label(conn, company_ticker)
        articles = fetch_company_articles(conn, company_ticker, rescore)

        stored = 0
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            # Work in chunks and save each one, so a crash halfway keeps the progress.
            for start in range(0, len(articles), SAVE_EVERY):
                chunk = articles[start:start + SAVE_EVERY]
                # pool.map keeps the input order, so score i belongs to article i.
                scores = list(pool.map(lambda a: score_article(company, a), chunk))
                stored += store_scores(conn, chunk, scores)
                print(f"  {company_ticker}: {stored}/{len(articles)}")
        return stored
    finally:
        conn.close()


def store_scores(conn, articles, scores):
    """Write each score onto its article_company row, all in one transaction."""
    # strict=True raises if the lengths differ, instead of silently dropping rows.
    params = [
        (score, article["article_id"], article["company_id"])
        for article, score in zip(articles, scores, strict=True)
    ]
    with conn:
        conn.executemany(
            "UPDATE article_company SET relevance = ? "
            "WHERE article_id = ? AND company_id = ?",
            params,
        )
    return len(params)


def score_all_companies(rescore=False):
    """Score every company's unscored articles. rescore=True redoes all of them."""
    check_ollama()

    conn = db_ops.init_db()
    try:
        query = """
            SELECT DISTINCT c.ticker
            FROM companies c
            JOIN article_company ac ON ac.company_id = c.id
        """
        if not rescore:
            query += " WHERE ac.relevance IS NULL"
        tickers = [row["ticker"] for row in conn.execute(query)]
    finally:
        conn.close()

    if not tickers:
        print("Nothing to score")
        return 0

    total = 0
    for ticker in tickers:
        stored = score_company_relevance(ticker, rescore)
        print(f"{ticker}: scored {stored} articles")
        total += stored

    print(f"Done: {total} articles scored across {len(tickers)} companies")
    return total


if __name__ == "__main__":
    score_all_companies()
