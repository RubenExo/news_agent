---
name: news-impact
description: Fetches a company's recent news from Finnhub, rates how much each article is about the company, and estimates the likely short-term effect on the stock of every listed company it affects, including suppliers, customers and competitors the article doesn't name. Use when the user asks what's happening with a stock, why a stock moved, which news matters for a ticker, or how a news story affects other companies.
---

# News impact

Turn a company's recent news into a short, sourced read on what matters for its
stock and for the other listed companies it affects.

You fetch the news with the bundled script, then do the rating yourself using
the rubrics below. Ratings are estimates from headlines and summaries, not
facts and not financial advice.

## Setup (once)

The script needs a free Finnhub API key:

1. Sign up at https://finnhub.io/register (no credit card).
2. Copy the key from https://finnhub.io/dashboard.
3. Set it as the environment variable `FINNHUB_API_KEY`.

If the script reports that `FINNHUB_API_KEY` is not set, tell the user these
steps. Never ask the user to paste the key into the chat.

The free plan allows 60 calls a minute. Each ticker costs 2 calls.

## Step 1: Fetch the news

Run from this skill's folder:

```bash
python scripts/fetch_news.py NVDA --days 7 --limit 20
```

- Several tickers at once: `python scripts/fetch_news.py NVDA AMD TSM`
- `--days` (1-30, default 7) is how far back to look. Use 1-3 for "today" or
  "this week" questions about fast-moving stocks.
- `--limit` (1-50, default 20) is the most articles per ticker. Keep it at 20
  or below unless the user asks for more.
- `--no-summary` drops summaries for a quick headline scan.

The output is JSON: for each ticker, the company's name and industry, and its
articles (headline, source, published time in UTC, related tickers, URL,
summary). If `company` is `null`, Finnhub doesn't know the ticker: tell the
user and ask them to check it. Errors are printed as `{"error": "..."}`; pass
the message on to the user in plain words.

Use the company's name from the output, not just the ticker, when judging
articles.

## Step 2: Rate relevance

For each article, pick exactly one level for how much it is about the company:

| Level | Meaning |
|---|---|
| none | Not about the company. It may only appear in a list of tickers, or not at all. |
| mentioned | Named in passing, or the article is about its industry, sector or competitors without saying much about it. |
| secondary | One of several main subjects, or the article describes something that clearly affects it (a deal, a rival's product aimed at it, its supplier or customer). |
| primary | Mainly about the company, its products, its stock or its people. |

Rules:

- If the company, its products or its CEO are the subject of the headline, choose primary.
- If the headline is about another company competing with, targeting or depending on this company, choose secondary.
- If the company is not named in the headline or summary, choose none or mentioned, never higher.

Drop `none` and `mentioned` articles from the analysis. Finnhub often tags
articles with tickers they barely mention.

## Step 3: Rate impact

For each remaining article, list every publicly traded company it is about or
clearly affects:

- the companies it names, and
- companies it clearly affects without naming them (for example a key
  supplier, customer or direct competitor), only when the effect is clear.

Use each company's main US-listed ticker (NYSE or Nasdaq; the ADR for foreign
companies, for example TSM for TSMC). Leave out private companies and
companies with no stock listing.

For each company, rate the likely short-term effect of this news on its stock
price:

| Level | Use when |
|---|---|
| strongly positive | Major good news: big contract, large earnings beat, key approval |
| positive | Good news that moderately improves the outlook |
| neutral | Named, but the news doesn't change its outlook |
| negative | Bad news that moderately hurts the outlook |
| strongly negative | Major bad news: lost key customer, large miss, investigation, recall |

Judge only from the headline and summary. Don't fetch the full article unless
the user asks for a deeper look at one story.

## Step 4: Answer

Lead with the answer to the user's question in one or two sentences, then the
evidence. A good default layout:

```
**NVDA, last 7 days: leaning positive** (based on 9 relevant articles of 20 fetched)

Biggest stories
- 2026-12-03, Reuters: "Headline..." → NVDA strongly positive; also TSM positive (supplier)
- 2026-12-01, CNBC: "Headline..." → NVDA negative

Other companies affected
- TSM: positive (2 articles), AMD: negative (1 article)
```

- Sort stories by strength of impact, then by date (newest first).
- Always cite the headline, source and date. Link the URL when the user may
  want to read it.
- Say how many articles the answer is based on, and the time window.
- If several articles cover the same event, group them as one story.
- If nothing relevant came back, say so. Don't fill the gap from your own
  knowledge without saying that's what you're doing.
- When the user asks for a "score", map impact to numbers only if they want
  one: strongly negative -1, negative -0.5, neutral 0, positive 0.5,
  strongly positive 1, averaged over relevant articles.

## Limits to state when relevant

- Ratings are estimates from headlines and summaries, made by an AI. They are
  not financial advice and don't predict prices.
- Finnhub's free plan covers roughly the last year of company news; this skill
  looks back at most 30 days.
- News often arrives after a price has already moved. Don't claim an article
  caused a move unless the timing and content clearly support it.
