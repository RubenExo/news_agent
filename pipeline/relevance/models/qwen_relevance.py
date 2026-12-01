"""Relevance scoring with Qwen through Ollama. Scores go into article_company.relevance_qwen."""
import json
from concurrent.futures import ThreadPoolExecutor

import requests

from pipeline import database_operations as db_ops
from pipeline.config import RELEVANCE
from pipeline.relevance import common

SCORE_COLUMN = "relevance_qwen"

OLLAMA_URL = RELEVANCE["ollama_url"]  # Ollama's local server
MODEL = RELEVANCE["model"]
WORKERS = RELEVANCE["workers"]        # requests sent to Ollama at the same time
SAVE_EVERY = RELEVANCE["save_every"]  # write scores to the DB every N articles

# Long summaries are cut to this many characters to keep each request fast.
MAX_SUMMARY_CHARS = RELEVANCE["max_summary_chars"]

# The model picks one named level; the database stores the matching 0..1 value,
# so the columns stay comparable with Jeff's scores and the frontend's slider.
LEVELS = {
    "none": 0.0,        # not about the company
    "mentioned": 1 / 3,  # named in passing, or only about its industry/competitors
    "secondary": 2 / 3,  # one of several main subjects, or clearly affected
    "primary": 1.0,     # the article is mainly about the company
}

# Ollama forces the reply to match this, so it's always one of the levels above.
REPLY_SCHEMA = {
    "type": "object",
    "properties": {"relevance": {"type": "string", "enum": list(LEVELS)}},
    "required": ["relevance"],
}

PROMPT = """How relevant is this news article to {company}?

Pick exactly one level:
- none: the article is not about the company. It may name the company only in a list of tickers, or not at all.
- mentioned: the company is named in passing, or the article is about its industry, sector or competitors without saying much about the company itself.
- secondary: the company is one of several main subjects, or the article describes something that clearly affects it (a deal, a rival's product aimed at it, its supplier or customer).
- primary: the article is mainly about the company, its products, its stock or its people.

Rules:
- If the company, its products or its CEO are the subject of the headline, choose primary.
- If the headline is about another company competing with, targeting or depending on this company, choose secondary.
- If the company is not named in the headline or summary, choose none or mentioned, never higher.

Headline: {headline}
Summary: {summary}"""


def score_all_articles():
    """Score every article-company pair again, overwriting earlier Qwen scores."""
    return _score(only_new=False)


def score_new_articles():
    """Score only the article-company pairs Qwen hasn't scored yet."""
    return _score(only_new=True)


def check_ollama():
    """Fail early with a clear message if Ollama isn't running or the model is missing."""
    try:
        tags = requests.get(f"{OLLAMA_URL}/api/tags", timeout=5).json()
    except requests.ConnectionError:
        raise RuntimeError(f"Ollama isn't running at {OLLAMA_URL}. Start the Ollama app and try again.")
    installed = [m["name"] for m in tags.get("models", [])]
    if MODEL not in installed:
        raise RuntimeError(f"Model {MODEL} isn't downloaded. Run: ollama pull {MODEL}")


def score_article(company, article):
    """Ask the model for a relevance level and return its 0..1 value (see LEVELS)."""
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
    level = json.loads(response.json()["message"]["content"])["relevance"]
    return LEVELS[level]  # the database stores 0..1


def score_company(conn, ticker, only_new, column=SCORE_COLUMN):
    """Score one company's articles. column is only changed by score_relevance.py,
    which still writes to the original shared "relevance" column."""
    company = common.company_label(conn, ticker)
    articles = common.fetch_company_articles(conn, ticker, column, only_new)

    stored = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        # Work in chunks and save each one, so a crash halfway keeps the progress.
        for start in range(0, len(articles), SAVE_EVERY):
            chunk = articles[start:start + SAVE_EVERY]
            # pool.map keeps the input order, so score i belongs to article i.
            scores = list(pool.map(lambda a: score_article(company, a), chunk))
            stored += common.store_scores(conn, column, chunk, scores)
            print(f"  {ticker}: {stored}/{len(articles)}")
    return stored


def _score(only_new):
    conn = db_ops.init_db()
    try:
        tickers = common.tickers_to_score(conn, SCORE_COLUMN, only_new)
        if not tickers:
            print("Qwen: nothing to score")
            return 0

        check_ollama()
        total = 0
        for ticker in tickers:
            stored = score_company(conn, ticker, only_new)
            print(f"{ticker}: scored {stored} articles")
            total += stored
    finally:
        conn.close()

    print(f"Qwen done: {total} articles scored across {len(tickers)} companies")
    return total


if __name__ == "__main__":
    score_new_articles()
