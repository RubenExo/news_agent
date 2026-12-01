import jeff
from pipeline import database_operations as db_ops
from pipeline.config import RELEVANCE
import sqlite3 as sql
import datetime

MAX_BATCH = RELEVANCE["max_batch"]  # Jeff refuses more than 256 inputs in one .many() call

# Summaries longer than this are scored by their headline instead. Jeff refuses
# inputs over its token limit (it doesn't say what that is), so stay well clear.
# Your longest summary is ~960 characters.
MAX_SUMMARY_CHARS = RELEVANCE["max_summary_chars"]

PARTLY_WEIGHT = RELEVANCE["partly_weight"]


def init_model():
    # backend="torch" still runs on the GPU when CUDA is available. Jeff's "fast"
    # backend needs Triton, which has no official Windows build.
    client = jeff.Jeff.local(["passage-relevant"], backend=RELEVANCE["backend"])
    return client


def fetch_company_articles(conn, company_ticker):
    """All of one company's unscored articles, in one query."""
    return conn.execute(
        """
        SELECT ac.article_id, ac.company_id, a.headline, a.summary
        FROM article_company ac
        JOIN articles a  ON a.id = ac.article_id
        JOIN companies c ON c.id = ac.company_id
        WHERE c.ticker = ? AND ac.relevance IS NULL
        """,
        (company_ticker,),
    ).fetchall()


def text_to_score(article):
    """The summary, unless it's empty or too long; then the headline."""
    summary = (article["summary"] or "").strip()
    if summary and len(summary) <= MAX_SUMMARY_CHARS:
        return summary
    return article["headline"]


def score_company_relevance(client, company_ticker):

    check = client.function(
        "jeff.retrieval.passage-relevant.relevant",
        context={
            "source": "news article summary (or headline when there is no summary)",
            "question": f"How relevant is this article to company with the ticker {company_ticker}?",
        },
    )

    conn = db_ops.init_db()
    try:
        articles = fetch_company_articles(conn, company_ticker)
        texts = [text_to_score(article) for article in articles]

        # .many() keeps the input order, so result i belongs to text i.
        # It takes at most 256 inputs, so longer lists go in 256-sized chunks.
        decisions = [
            decision
            for start in range(0, len(texts), MAX_BATCH)
            for decision in check.many(texts[start:start + MAX_BATCH])
        ]
        # yes counts fully, partly counts PARTLY_WEIGHT (0.5 = half)
        scores = [
            decision.probabilities.get("yes", 0.0) + PARTLY_WEIGHT * decision.probabilities.get("partly", 0.0)
            for decision in decisions
        ]

        return store_scores(conn, articles, scores)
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


def score_all_companies():
    """Score every company that still has unscored articles."""
    conn = db_ops.init_db()
    try:
        tickers = [
            row["ticker"]
            for row in conn.execute(
                """
                SELECT DISTINCT c.ticker
                FROM companies c
                JOIN article_company ac ON ac.company_id = c.id
                WHERE ac.relevance IS NULL
                """
            )
        ]
    finally:
        conn.close()

    if not tickers:
        print("Nothing to score")
        return 0

    client = init_model()
    total = 0
    for ticker in tickers:
        stored = score_company_relevance(client, ticker)
        print(f"{ticker}: scored {stored} articles")
        total += stored

    print(f"Done: {total} articles scored across {len(tickers)} companies")
    return total


if __name__ == "__main__":
    score_all_companies()
