import os
import json
from datetime import datetime, timezone

import requests
from pipeline import database_operations as db_ops
from pipeline.config import AGENT, IMPACT, TICKERS

API_KEY = os.environ["GROQ_API_KEY"]
BASE_URL = "https://api.groq.com/openai/v1"  # Groq speaks the OpenAI chat format
# Not the impact model: each Groq model has its own daily token limit,
# so the agent can still answer while an impact run has used up its budget.
MODEL = AGENT["model"]

MIN_RELEVANCE = IMPACT["min_relevance"]          # only articles at least this relevant to a company

# Most articles one tool call returns. Each one carries its full summary, and the
# agent model allows 8K tokens a minute, so 15 long articles could go over it.
MAX_LIMIT = 10

# What each stored number means (same scales as the pipeline uses).
IMPACT_LABELS = {
    -1.0: "strongly negative",
    -0.5: "negative",
    0.0: "neutral",
    0.5: "positive",
    1.0: "strongly positive",
}
RELEVANCE_LABELS = {
    0.0: "none",
    0.33: "mentioned",
    0.67: "secondary",
    1.0: "primary",
}

# Columns both article queries return. Articles have no ticker column: the link
# to a company lives in article_company, so every query joins through it.
ARTICLE_COLUMNS = """
    a.id, a.headline, a.summary, a.url, a.source, a.published_at,
    ac.relevance, ac.impact
"""

SYSTEM = """You answer questions about stock news stored in a database. Use the tools; don't guess.

How the data was made:
- Articles come from Finnhub company news.
- "relevance" was rated by a small local model; "impact"(how impactful is the news to the company stock price) by a larger model
  reading only the headline and summary. Both are estimates, not facts.
- "not scored" means that article/company pair hasn't been rated yet.

When answering:
- Answer in 2-4 sentences, then list the articles you used (headline, source, date).
- Say how many articles your answer is based on.
- You can't see stock prices, only news. Say what may or likely explains a move
  ("this could explain..."), never that an article caused it.
- If the tools return no articles, say so instead of guessing."""

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_recent_articles",
            "description": "A company's newest news articles that are actually about it, newest first. "
                           "Use for questions about what is happening with a company lately.",
            "parameters": {
                "type": "object",
                "properties": {
                    "ticker": {
                        "type": "string",
                        "enum": TICKERS,  # only tickers you have data for
                        "description": "The company's stock ticker, e.g. NVDA",
                    },
                    "limit": {
                        "type": "integer",
                        "description": f"How many articles to return (1-{MAX_LIMIT})",
                    },
                },
                "required": ["ticker"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_impactful_articles",
            "description": "Get the most impactful articles from a company, sorted by absolute impact then date. "
                           "Use for questions about why any big movements is happening to a companies price recently.",
            "parameters": {
                "type": "object",
                "properties": {
                    "ticker": {
                        "type": "string",
                        "enum": TICKERS,  # only tickers you have data for
                        "description": "The company's stock ticker, e.g. NVDA",
                    },
                    "limit": {
                        "type": "integer",
                        "description": f"How many articles to return (1-{MAX_LIMIT})",
                    },
                },
                "required": ["ticker"],
            },
        },
    },
]



def _label(value, labels):
    """The label for a stored score, or 'not scored' if it's empty.
    Picks the nearest level, so 0.333 still finds "mentioned"."""
    if value is None:
        return "not scored"

    return labels[min(labels, key=lambda level: abs(level - value))]


def _to_dicts(rows):
    """Rows as plain dicts the LLM can read: a readable time, and labels instead of numbers."""
    articles = []
    for row in rows:
        article = dict(row)
        article["published_at"] = datetime.fromtimestamp(
            article["published_at"], tz=timezone.utc
        ).strftime("%Y-%m-%d %H:%M UTC")
        article["impact"] = _label(article["impact"], IMPACT_LABELS)
        article["relevance"] = _label(article["relevance"], RELEVANCE_LABELS)
        articles.append(article)

    return articles

def get_recent_articles(conn, ticker, limit=10, min_relevance=MIN_RELEVANCE):
    """The company's newest articles that are at least min_relevance relevant to it."""
    rows = conn.execute(
        f"""
        SELECT {ARTICLE_COLUMNS}
        FROM article_company ac
        JOIN articles a  ON a.id = ac.article_id
        JOIN companies c ON c.id = ac.company_id
        WHERE c.ticker = ? AND ac.relevance >= ?
        ORDER BY a.published_at DESC
        LIMIT ?
        """,
        (ticker, min_relevance, limit),
    ).fetchall()

    return _to_dicts(rows)


def get_impactful_articles(conn, ticker, limit=10):
    """The company's articles with the biggest likely effect on its stock,
    positive or negative. Articles the impact step hasn't analysed are left out.
    Ties (impact is one of five levels) go to the newer article."""
    rows = conn.execute(
        f"""
        SELECT {ARTICLE_COLUMNS}
        FROM article_company ac
        JOIN articles a  ON a.id = ac.article_id
        JOIN companies c ON c.id = ac.company_id
        WHERE c.ticker = ? AND ac.impact IS NOT NULL
        ORDER BY ABS(ac.impact) DESC, a.published_at DESC
        LIMIT ?
        """,
        (ticker, limit),
    ).fetchall()

    return _to_dicts(rows)

def system_prompt(conn):
    """SYSTEM plus what changes per run: the current time (the model doesn't know
    it, so it can't tell what "recent" means) and the tracked companies by name
    (users say "Nvidia", the tools need "NVDA")."""
    names = dict(conn.execute(
        f"SELECT ticker, company_name FROM companies WHERE ticker IN ({','.join('?' * len(TICKERS))})",
        TICKERS,
    ).fetchall())
    companies = "\n".join(f"- {t}: {names.get(t) or 'name unknown'}" for t in TICKERS)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return f"{SYSTEM}\n\nCurrent time: {now}\n\nCompanies you have news for:\n{companies}"


# Tool name (what the model sends) -> the Python function to run.
FUNCTIONS = {
    "get_recent_articles": get_recent_articles,
    "get_impactful_articles": get_impactful_articles,
}

def ask_model(messages):
    body = {
        "model": MODEL,
        "messages": messages,
        "tools": TOOLS,
        "reasoning_effort": AGENT["reasoning_effort"],
    }

    response = requests.post(
        f"{BASE_URL}/chat/completions",
        headers={"Authorization": f"Bearer {API_KEY}"},
        json=body,
        timeout=60,
    )

    if not response.ok:
        print(response.status_code, response.text)  # Groq explains what went wrong here
        response.raise_for_status()

    return response.json()["choices"][0]["message"]


def ask_agent(conn, user_prompt, max_steps = 6, tool_log=None):
    """The agent's answer. Pass a list as tool_log to get each tool call added to
    it as {"name": ..., "args": {...}}, so the frontend can show what it looked up."""

    messages = [
        {"role": "system", "content": system_prompt(conn)},
        {"role": "user", "content": user_prompt}
    ]

    for _ in range(max_steps):
        message = ask_model(messages)
        messages.append(message)

        if not message.get("tool_calls"):
            return message["content"]

        messages.extend(run_functions(conn, message["tool_calls"], tool_log))

    return "Stopped: the agent used too many steps."

def run_functions(conn, tool_calls, tool_log=None):

    results = []

    for tool_call in tool_calls:
        name = tool_call["function"]["name"]

        try:
            args = json.loads(tool_call["function"]["arguments"])

            # in case model didnt choose a limit
            if "limit" in args:
                args["limit"] =  max(1, min(int(args["limit"]), MAX_LIMIT))

            if tool_log is not None:
                tool_log.append({"name": name, "args": args})

            function = FUNCTIONS[name]
            output = function(conn, **args)

        except Exception as e:
            output = {"error": f"{type(e).__name__}: {e}"}  # the model sees the error and can retry

        print(f"  -> {name}({tool_call['function']['arguments']})")

        results.append({
            "role": "tool",
            "tool_call_id": tool_call["id"],
            "content": json.dumps(output, ensure_ascii=False, default=str),
        })

    return results

def main():
    conn = db_ops.init_db()

    try:
        prompt = input("Ask the agent something:\n")
        print(ask_agent(conn, prompt))
    finally:
        conn.close()

if __name__ == "__main__":
    main()

