from pipeline import ingest_news
from pipeline import score_impact
from pipeline.relevance import score_relevance
from pipeline.config import TICKERS, INGEST


def main():
    ingest_news.backfill(TICKERS, days=INGEST["days"])
    score_relevance.score_all_companies()
    score_impact.score_new_articles()
    # The impact step links articles to companies they weren't linked to yet,
    # and those new links have no relevance score. Score only those (not a rescore).
    score_relevance.score_all_companies()


if __name__ == "__main__":
    main()
