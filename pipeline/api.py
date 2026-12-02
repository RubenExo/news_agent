"""A small read-only JSON API over db/news.db for the frontend.

Run from the project folder:  python -m pipeline.api
Serves on http://127.0.0.1:8000 (only reachable from this machine).
"""
import json
import sqlite3 as sql
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from pathlib import Path

import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
# Same file as database_operations.DB_PATH. Not imported from there, because that
# module pulls in fetch_news, which needs FINNHUB_API_KEY; the API needs no keys
# (except /api/ask, which loads the agent only when it's used).
DB_PATH = PROJECT_ROOT / "db" / "news.db"

HOST = "127.0.0.1"
PORT = 8000


def load_agent():
    """The agent module, imported on the first question rather than at startup.

    It needs GROQ_API_KEY (and FINNHUB_API_KEY, via database_operations), while
    the rest of the API needs no keys, so a missing key only breaks /api/ask.
    Raises KeyError naming the missing variable.
    """
    # When this file is run directly (python pipeline/api.py), the project folder
    # isn't on the import path, so "from pipeline import ..." would fail.
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))
    from pipeline import agent
    return agent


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
    """One company's articles with relevance and impact. Each article also lists
    the impact on the other companies it affects (empty until analysed)."""
    rows = conn.execute(
        """
        SELECT a.id, a.headline, a.summary, a.url, a.source, a.published_at,
               a.impact_scored_at IS NOT NULL AS analysed,
               ac.relevance, ac.impact
        FROM article_company ac
        JOIN articles a  ON a.id = ac.article_id
        JOIN companies c ON c.id = ac.company_id
        WHERE c.ticker = ?
        ORDER BY ac.relevance DESC
        """,
        (ticker,),
    ).fetchall()

    others = {}
    for row in conn.execute(
        """
        SELECT ac.article_id, c.ticker, ac.impact
        FROM article_company ac
        JOIN companies c ON c.id = ac.company_id
        WHERE ac.impact IS NOT NULL AND c.ticker != ?
          AND ac.article_id IN (
              SELECT ac2.article_id FROM article_company ac2
              JOIN companies c2 ON c2.id = ac2.company_id
              WHERE c2.ticker = ?
          )
        ORDER BY ac.impact DESC
        """,
        (ticker, ticker),
    ):
        others.setdefault(row["article_id"], []).append({"ticker": row["ticker"], "impact": row["impact"]})

    articles = []
    for row in rows:
        article = dict(row)
        article["analysed"] = bool(article["analysed"])
        article["others"] = others.get(article["id"], [])
        articles.append(article)
    return articles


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

    def do_POST(self):
        if urlparse(self.path).path != "/api/ask":
            return self.send_json({"error": f"No endpoint at {self.path}"}, 404)

        try:
            length = int(self.headers.get("Content-Length", 0))
            question = json.loads(self.rfile.read(length) or b"{}").get("question", "").strip()
        except (ValueError, AttributeError):
            return self.send_json({"error": 'Send JSON like {"question": "..."}'}, 400)
        if not question:
            return self.send_json({"error": "The question is empty"}, 400)
        if len(question) > 1000:
            return self.send_json({"error": "Keep the question under 1000 characters"}, 400)

        try:
            agent = load_agent()
        except KeyError as e:
            return self.send_json({"error": f"The agent needs the {e.args[0]} environment variable; "
                                            "set it and restart the API"}, 503)

        tools = []
        try:
            with connect() as conn:
                answer = agent.ask_agent(conn, question, tool_log=tools)
        except requests.HTTPError as e:
            status = e.response.status_code
            if status == 429:
                return self.send_json({"error": "Groq's rate limit was reached. Wait a minute and ask again."}, 429)
            return self.send_json({"error": f"Groq returned {status}"}, 502)
        except requests.RequestException as e:
            return self.send_json({"error": f"Couldn't reach Groq: {e}"}, 502)

        self.send_json({"answer": answer, "tools": tools})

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
