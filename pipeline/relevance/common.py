"""Database helpers shared by every relevance model.

Each model writes to its own column (relevance_jeff, relevance_qwen, ...), so
"unscored" means NULL in that model's column, not in anyone else's.
"""
from pipeline.database_operations import RELEVANCE_COLUMNS

# The per-model columns, plus the original shared "relevance" column that
# score_relevance.py (and the API) still use.
ALLOWED_COLUMNS = ("relevance",) + RELEVANCE_COLUMNS


def check_column(column):
    # SQLite can't take a column name as a ? parameter, so it goes into the SQL
    # with an f-string. Only names from ALLOWED_COLUMNS are allowed in.
    if column not in ALLOWED_COLUMNS:
        raise ValueError(f"Unknown relevance column {column!r}; expected one of {ALLOWED_COLUMNS}")


def tickers_to_score(conn, column, only_new):
    """Tickers that have articles to score: all of them, or only those with unscored rows."""
    check_column(column)
    query = """
        SELECT DISTINCT c.ticker
        FROM companies c
        JOIN article_company ac ON ac.company_id = c.id
    """
    if only_new:
        query += f" WHERE ac.{column} IS NULL"
    query += " ORDER BY c.ticker"
    return [row["ticker"] for row in conn.execute(query)]


def fetch_company_articles(conn, ticker, column, only_new):
    """One company's articles: only the ones this model hasn't scored, or all of them."""
    check_column(column)
    query = """
        SELECT ac.article_id, ac.company_id, a.headline, a.summary
        FROM article_company ac
        JOIN articles a  ON a.id = ac.article_id
        JOIN companies c ON c.id = ac.company_id
        WHERE c.ticker = ?
    """
    if only_new:
        query += f" AND ac.{column} IS NULL"
    return conn.execute(query, (ticker,)).fetchall()


def store_scores(conn, column, articles, scores):
    """Write each score into this model's column, all in one transaction."""
    check_column(column)
    # strict=True raises if the lengths differ, instead of silently dropping rows.
    params = [
        (score, article["article_id"], article["company_id"])
        for article, score in zip(articles, scores, strict=True)
    ]
    with conn:
        conn.executemany(
            f"UPDATE article_company SET {column} = ? WHERE article_id = ? AND company_id = ?",
            params,
        )
    return len(params)


def company_label(conn, ticker):
    """"Nvidia (NVDA)" when we know the name, so the model doesn't have to guess
    what a ticker means. Falls back to "the company with stock ticker NVDA"."""
    row = conn.execute("SELECT company_name FROM companies WHERE ticker = ?", (ticker,)).fetchone()
    if row and row["company_name"]:
        return f"{row['company_name']} ({ticker})"
    return f"the company with stock ticker {ticker}"
