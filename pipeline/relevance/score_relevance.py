"""The original relevance scorer: Qwen via Ollama, writing to the shared
article_company.relevance column that main.py and the API use.

The real work now lives in models/qwen_relevance.py (the model) and common.py
(the database). This file keeps its old functions so nothing that calls them
breaks, but each one just hands off to those modules with column="relevance".
"""
from pipeline import database_operations as db_ops
from pipeline.relevance import common
from pipeline.relevance.models import qwen_relevance as qwen

COLUMN = "relevance"

# Kept so code that read these from here still finds them.
OLLAMA_URL = qwen.OLLAMA_URL
MODEL = qwen.MODEL
WORKERS = qwen.WORKERS
SAVE_EVERY = qwen.SAVE_EVERY
MAX_SUMMARY_CHARS = qwen.MAX_SUMMARY_CHARS
REPLY_SCHEMA = qwen.REPLY_SCHEMA
PROMPT = qwen.PROMPT

check_ollama = qwen.check_ollama
score_article = qwen.score_article
company_label = common.company_label


def fetch_company_articles(conn, company_ticker, rescore=False):
    """One company's articles: only unscored ones, or all of them if rescore=True."""
    return common.fetch_company_articles(conn, company_ticker, COLUMN, only_new=not rescore)


def store_scores(conn, articles, scores):
    """Write each score onto its article_company row, all in one transaction."""
    return common.store_scores(conn, COLUMN, articles, scores)


def score_company_relevance(company_ticker, rescore=False):
    conn = db_ops.init_db()
    try:
        return qwen.score_company(conn, company_ticker, only_new=not rescore, column=COLUMN)
    finally:
        conn.close()


def score_all_companies(rescore=False):
    """Score every company's unscored articles. rescore=True redoes all of them."""
    check_ollama()

    conn = db_ops.init_db()
    try:
        tickers = common.tickers_to_score(conn, COLUMN, only_new=not rescore)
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
