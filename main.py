from pipeline import ingest_news
from pipeline import score_relevance
from pipeline.config import TICKERS, INGEST


def main():
    ingest_news.backfill(TICKERS, days=INGEST["days"])
    score_relevance.score_all_companies()


if __name__ == "__main__":
    main()
