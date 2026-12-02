"""Stage 2: ask an LLM on Groq which listed companies an article affects, and how.

For each relevant article, one call returns every affected company with a
likely stock impact. Each one is stored in article_company.impact (-1..1).
Companies the LLM names that aren't in the database yet are added, but only
when Finnhub knows the ticker, so private companies and made-up tickers are
skipped. articles.impact_scored_at marks an article as done.

Every answer is also appended to data/impact_results.jsonl, keyed by article
URL. If the database is wiped and the articles are fetched again, the saved
answers are put back without calling Groq (restore_saved_results).
"""
import json
import os
import time

import requests

from pipeline import database_operations as db_ops
from pipeline.config import IMPACT, TICKERS

API_KEY = os.environ["GROQ_API_KEY"]
BASE_URL = "https://api.groq.com/openai/v1"  # Groq speaks the OpenAI chat format
MODEL = IMPACT["model"]

MIN_RELEVANCE = IMPACT["min_relevance"]          # only articles at least this relevant to a company
MAX_ARTICLES = IMPACT["max_articles_per_run"]    # caps Groq usage per run; null (None) = no cap, stop at the daily limit
MAX_RETRIES = IMPACT["max_retries"]              # retries when Groq rate-limits a call

# Per-minute limits ask for waits of a few minutes; the daily limit asks for
# much longer. Anything over this is treated as "done for today".
MAX_WAIT_SECONDS = 600

# One JSON object per line: the LLM's answer for one article. Survives a database wipe.
RESULTS_PATH = db_ops.PROJECT_ROOT / "data" / "impact_results.jsonl"


# Tickers the LLM gives that should be stored as another ticker. The Finnhub
# check only proves a ticker exists, not that it's the company the LLM meant.
TICKER_ALIASES = {
    "GOOG": "GOOGL",  # Alphabet's other share class; keep all Alphabet news on one ticker
    "ANTH": "ANT",    # ANTH is Anthera Pharmaceuticals (defunct OTC); Anthropic is ANT
}


class DailyLimitReached(Exception):
    """Groq asked us to wait longer than MAX_WAIT_SECONDS: stop for today."""

# The LLM picks one level; the database stores the matching -1..1 value.
IMPACT_LEVELS = {
    "strongly negative": -1.0,
    "negative": -0.5,
    "neutral": 0.0,
    "positive": 0.5,
    "strongly positive": 1.0,
}

# Groq's strict mode forces the reply to match this exactly.
REPLY_SCHEMA = {
    "type": "object",
    "properties": {
        "companies": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "ticker": {"type": "string"},
                    "name": {"type": "string"},
                    "impact": {"type": "string", "enum": list(IMPACT_LEVELS)},
                },
                "required": ["ticker", "name", "impact"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["companies"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = """You analyse financial news for its likely effect on the stock of each company involved.

List every publicly traded company the article is about or clearly affects:
- the companies it names, and
- companies it clearly affects without naming them (for example a key supplier, customer or direct competitor), only when the effect is clear.
Always include every company under "Linked companies".

Use each company's main US-listed ticker (NYSE or Nasdaq; the ADR for foreign companies, for example TSM for TSMC).
Use the ticker exactly as written in the article when it gives one. Otherwise use a ticker only when you know it well;
if you're unsure which ticker a company trades under, leave that company out.
Leave out private companies and companies with no stock listing.

For each company, rate the likely short-term effect of this news on its stock price:
strongly negative, negative, neutral, positive or strongly positive.
Use neutral when the company is named but the news doesn't change its outlook."""


def chat(messages, json_schema=None):
    """Send a chat to Groq and return the model's reply text.

    messages: a list like [{"role": "system", "content": "..."},
                           {"role": "user", "content": "..."}]
    json_schema: optional JSON schema dict. When given, the reply is forced
                 to match it exactly (Groq's strict structured outputs), so
                 json.loads() on the reply always works.
    """
    body = {
        "model": MODEL,
        "messages": messages,
        # gpt-oss models "think" before answering, and those thinking tokens
        # count against the free daily token limit. "low" keeps that small.
        "reasoning_effort": IMPACT["reasoning_effort"],
    }
    if json_schema is not None:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "result", "strict": True, "schema": json_schema},
        }

    response = requests.post(
        f"{BASE_URL}/chat/completions",
        headers={"Authorization": f"Bearer {API_KEY}"},
        json=body,
        timeout=IMPACT["timeout_seconds"],
    )
    response.raise_for_status()  # 401 = bad key, 429 = rate limited (see retry-after header)
    return response.json()["choices"][0]["message"]["content"]


def chat_with_retry(messages, json_schema=None):
    """chat(), but waits and tries again when Groq says we're sending too fast (429)."""
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            return chat(messages, json_schema)
        except requests.HTTPError as e:
            if e.response is None or e.response.status_code != 429 or attempt == MAX_RETRIES:
                raise
            wait = float(e.response.headers.get("retry-after", 10 * attempt))
            if wait > MAX_WAIT_SECONDS:
                raise DailyLimitReached(f"Groq asks to wait {wait / 60:.0f} minutes") from e
            print(f"  Groq rate limit, waiting {wait:.0f}s")
            time.sleep(wait)


def load_saved_results():
    """Saved LLM answers from RESULTS_PATH, as {url: record}. Later lines win."""
    if not RESULTS_PATH.exists():
        return {}
    saved = {}
    with open(RESULTS_PATH, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                record = json.loads(line)
                saved[record["url"]] = record
    return saved


def save_result(article, companies, analysed_at=None):
    """Append one article's LLM answer to RESULTS_PATH."""
    RESULTS_PATH.parent.mkdir(exist_ok=True)
    record = {
        "url": article["url"],
        "finnhub_id": article["finnhub_id"],
        "headline": article["headline"],
        "model": MODEL,
        "analysed_at": analysed_at or int(time.time()),
        "companies": companies,
    }
    with open(RESULTS_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def restore_saved_results(conn):
    """Put saved answers back for articles in the database that aren't analysed yet.

    No Groq calls. Matches on URL, so it works after a wipe and re-fetch,
    when article ids have changed. Returns how many articles were restored.
    """
    saved = load_saved_results()
    if not saved:
        return 0
    restored = 0
    for article in conn.execute("SELECT id, url FROM articles WHERE impact_scored_at IS NULL").fetchall():
        record = saved.get(article["url"])
        if record:
            store_impacts(conn, article["id"], record["companies"], analysed_at=record["analysed_at"])
            restored += 1
    return restored


def save_existing_results(conn):
    """Write analysed articles that aren't in RESULTS_PATH yet (for example ones
    analysed before the file existed), rebuilt from the database."""
    saved = load_saved_results()
    names = {value: name for name, value in IMPACT_LEVELS.items()}
    written = 0
    for article in conn.execute(
        "SELECT id, url, finnhub_id, headline, impact_scored_at FROM articles WHERE impact_scored_at IS NOT NULL"
    ).fetchall():
        if article["url"] in saved:
            continue
        companies = [
            {"ticker": row["ticker"], "name": row["company_name"] or "", "impact": names[row["impact"]]}
            for row in conn.execute(
                """SELECT c.ticker, c.company_name, ac.impact FROM article_company ac
                   JOIN companies c ON c.id = ac.company_id
                   WHERE ac.article_id = ? AND ac.impact IS NOT NULL""",
                (article["id"],),
            )
        ]
        save_result(article, companies, analysed_at=article["impact_scored_at"])
        written += 1
    return written


def articles_to_analyse(conn, limit=MAX_ARTICLES):
    """Newest articles not analysed yet that are relevant enough to at least one company.
    limit=None means all of them."""
    return conn.execute(
        """
        SELECT a.id, a.url, a.finnhub_id, a.headline, a.summary
        FROM articles a
        WHERE a.impact_scored_at IS NULL
          AND EXISTS (
              SELECT 1 FROM article_company ac
              WHERE ac.article_id = a.id AND ac.relevance >= ?
          )
        ORDER BY a.published_at DESC
        LIMIT ?
        """,
        (MIN_RELEVANCE, -1 if limit is None else limit),  # LIMIT -1 = no limit in SQLite
    ).fetchall()


def linked_companies(conn, article_id):
    """The companies this article is already linked to (from Finnhub)."""
    return conn.execute(
        """
        SELECT c.ticker, c.company_name
        FROM article_company ac JOIN companies c ON c.id = ac.company_id
        WHERE ac.article_id = ?
        """,
        (article_id,),
    ).fetchall()


def tracked_companies_text(conn):
    """The tracked tickers with their names, one per line, so the LLM sees
    "TSM: Taiwan Semiconductor Manufacturing" and not just "TSM"."""
    names = dict(conn.execute(
        f"SELECT ticker, company_name FROM companies WHERE ticker IN ({','.join('?' * len(TICKERS))})",
        TICKERS,
    ).fetchall())
    return "\n".join(f"- {t}: {names.get(t) or 'name unknown'}" for t in TICKERS)


def ask_impact(conn, article):
    """One Groq call: every affected company and its impact level, as a list of dicts."""
    linked = linked_companies(conn, article["id"])
    linked_text = "\n".join(f"- {c['ticker']}: {c['company_name'] or 'name unknown'}" for c in linked)
    user = (
        f"Linked companies:\n{linked_text or '- none'}\n\n"
        f"Companies we track:\n{tracked_companies_text(conn)}\n\n"
        f"Headline: {article['headline']}\n"
        f"Summary: {article['summary'] or '(no summary)'}"
    )
    reply = chat_with_retry(
        [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}],
        json_schema=REPLY_SCHEMA,
    )
    return json.loads(reply)["companies"]


def store_impacts(conn, article_id, companies, analysed_at=None):
    """Save each company's impact for this article and mark the article as analysed.

    Adds missing companies (if Finnhub knows them) and missing article links.
    All in one transaction, so an article is never left half-saved.
    """
    stored, skipped, seen = [], [], set()
    with conn:
        for company in companies:
            ticker = company["ticker"].strip().upper()
            ticker = TICKER_ALIASES.get(ticker, ticker)
            if not ticker or ticker in seen:
                continue
            seen.add(ticker)

            company_id = db_ops.get_or_add_listed_company(conn, ticker, expected_name=company["name"])
            if company_id is None:
                skipped.append(ticker)
                continue

            conn.execute(
                "INSERT OR IGNORE INTO article_company (article_id, company_id) VALUES (?, ?)",
                (article_id, company_id),
            )
            conn.execute(
                "UPDATE article_company SET impact = ? WHERE article_id = ? AND company_id = ?",
                (IMPACT_LEVELS[company["impact"]], article_id, company_id),
            )
            stored.append(f"{ticker} {company['impact']}")

        conn.execute(
            "UPDATE articles SET impact_scored_at = ? WHERE id = ?",
            (analysed_at or int(time.time()), article_id),
        )
    return stored, skipped


def score_new_articles(limit=MAX_ARTICLES):
    """Analyse up to `limit` relevant articles that haven't been analysed yet
    (limit=None: all of them). Saved answers are restored first, for free."""
    conn = db_ops.init_db()
    try:
        restored = restore_saved_results(conn)
        if restored:
            print(f"Impact: restored {restored} saved results from {RESULTS_PATH.name}")

        articles = articles_to_analyse(conn, limit)
        if not articles:
            print("Impact: nothing to analyse")
            return 0

        done = 0
        for article in articles:
            try:
                companies = ask_impact(conn, article)
            except DailyLimitReached as e:
                print(f"  Stopping: {e}. The rest will be analysed on a later run.")
                break
            except requests.RequestException as e:
                # Not marked as analysed, so it's tried again next run.
                print(f"  article {article['id']}: Groq call failed ({e}); will retry next run")
                continue

            save_result(article, companies)  # saved before the database, so it's never lost
            stored, skipped = store_impacts(conn, article["id"], companies)
            done += 1
            print(f"  {article['headline'][:70]}")
            print(f"    {', '.join(stored) or 'no listed companies'}"
                  + (f"  (skipped, not on Finnhub or another company: {', '.join(skipped)})" if skipped else ""))
    finally:
        conn.close()

    print(f"Impact done: {done} of {len(articles)} articles analysed")
    return done


if __name__ == "__main__":
    # python -m pipeline.score_impact        (up to max_articles_per_run)
    # python -m pipeline.score_impact all    (every relevant article)
    import sys
    score_new_articles(limit=None if "all" in sys.argv[1:] else MAX_ARTICLES)
