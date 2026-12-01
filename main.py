from pipeline import ingest_news
from pipeline import score_impact
from pipeline.relevance import score_relevance
from pipeline.config import TICKERS, INGEST


def main():
    ingest_news.backfill(TICKERS, days=INGEST["days"])
    score_relevance.score_all_companies()
    score_impact.score_new_articles()


if __name__ == "__main__":
    main()
