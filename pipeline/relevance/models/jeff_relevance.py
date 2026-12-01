"""Relevance scoring with Jeff (local). Scores go into article_company.relevance_jeff."""
import jeff

from pipeline import database_operations as db_ops
from pipeline.config import RELEVANCE
from pipeline.relevance import common

SCORE_COLUMN = "relevance_jeff"

MAX_BATCH = 256  # Jeff refuses more than 256 inputs in one .many() call

# Summaries longer than this are scored by their headline instead. Jeff refuses
# inputs over its token limit (it doesn't say what that is), so stay well clear.
MAX_SUMMARY_CHARS = RELEVANCE["max_summary_chars"]


def score_all_articles():
    """Score every article-company pair again, overwriting earlier Jeff scores."""
    return _score(only_new=False)


def score_new_articles():
    """Score only the article-company pairs Jeff hasn't scored yet."""
    return _score(only_new=True)


def init_model():
    # backend="torch" still runs on the GPU when CUDA is available. Jeff's "fast"
    # backend needs Triton, which has no official Windows build.
    return jeff.Jeff.local(["passage-relevant"], backend="torch")


def text_to_score(article):
    """The summary, unless it's empty or too long; then the headline."""
    summary = (article["summary"] or "").strip()
    if summary and len(summary) <= MAX_SUMMARY_CHARS:
        return summary
    return article["headline"]


def score_company(conn, client, ticker, only_new):
    company = common.company_label(conn, ticker)
    check = client.function(
        "jeff.retrieval.passage-relevant.relevant",
        context={
            "source": "news article summary (or headline when there is no summary)",
            "question": f"How relevant is this article to {company}?",
        },
    )

    articles = common.fetch_company_articles(conn, ticker, SCORE_COLUMN, only_new)
    texts = [text_to_score(article) for article in articles]

    stored = 0
    # .many() keeps the input order, so result i belongs to text i.
    # Each 256-sized chunk is saved on its own, so a crash halfway keeps the progress.
    for start in range(0, len(articles), MAX_BATCH):
        decisions = check.many(texts[start:start + MAX_BATCH])
        # yes counts fully, partly counts half
        scores = [
            d.probabilities.get("yes", 0.0) + 0.5 * d.probabilities.get("partly", 0.0)
            for d in decisions
        ]
        stored += common.store_scores(conn, SCORE_COLUMN, articles[start:start + MAX_BATCH], scores)
        print(f"  {ticker}: {stored}/{len(articles)}")
    return stored


def _score(only_new):
    conn = db_ops.init_db()
    try:
        tickers = common.tickers_to_score(conn, SCORE_COLUMN, only_new)
        if not tickers:
            print("Jeff: nothing to score")
            return 0

        client = init_model()  # loading the model is slow, so only once per run
        total = 0
        for ticker in tickers:
            stored = score_company(conn, client, ticker, only_new)
            print(f"{ticker}: scored {stored} articles")
            total += stored
    finally:
        conn.close()

    print(f"Jeff done: {total} articles scored across {len(tickers)} companies")
    return total


if __name__ == "__main__":
    score_new_articles()
