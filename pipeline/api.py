"""A small read-only JSON API over db/news.db for the frontend.

Run from the project folder:  python -m pipeline.api
Serves on http://127.0.0.1:8000 (only reachable from this machine).
"""
import json
import sqlite3 as sql
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from pipeline.database_operations import DB_PATH

HOST = "127.0.0.1"
PORT = 8000


def connect():
    # Read-only, so the API can never change the data.
    conn = sql.connect(f"file:{DB_PATH.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sql.Row
    return conn


def get_companies(conn):
    rows = conn.execute(
        """
        SELECT c.ticker, c.company_name,
               COUNT(ac.article_id)  AS articles,
               COUNT(ac.relevance)   AS scored
        FROM companies c
        JOIN article_company ac ON ac.company_id = c.id
        GROUP BY c.id
        ORDER BY articles DESC
        """
    ).fetchall()
    return [dict(row) for row in rows]


def get_articles(conn, ticker):
    rows = conn.execute(
        """
        SELECT a.id, a.headline, a.summary, a.url, a.source, a.published_at, ac.relevance
        FROM article_company ac
        JOIN articles a  ON a.id = ac.article_id
        JOIN companies c ON c.id = ac.company_id
        WHERE c.ticker = ?
        ORDER BY ac.relevance DESC
        """,
        (ticker,),
    ).fetchall()
    return [dict(row) for row in rows]


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlparse(self.path)
        params = parse_qs(url.query)

        with connect() as conn:
            if url.path == "/api/companies":
                return self.send_json(get_companies(conn))
            if url.path == "/api/articles":
                ticker = params.get("ticker", [""])[0].upper()
                if not ticker:
                    return self.send_json({"error": "Add ?ticker=, for example ?ticker=NVDA"}, 400)
                return self.send_json(get_articles(conn, ticker))

        self.send_json({"error": f"No endpoint at {url.path}"}, 404)

    def send_json(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    print(f"API on http://{HOST}:{PORT}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
