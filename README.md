# news_agent

**An LLM pipeline that reads company news, works out which articles matter,
rates their likely effect on the stock, and answers questions like "Why might
NVDA be moving lately?"**

![Python](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)
![React](https://img.shields.io/badge/React-frontend-61DAFB?logo=react&logoColor=black)
![SQLite](https://img.shields.io/badge/SQLite-storage-003B57?logo=sqlite&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-Qwen3_8B-000000?logo=ollama&logoColor=white)
![Groq](https://img.shields.io/badge/Groq-gpt--oss-F55036)

Pulls company news from Finnhub, stores it in SQLite, and scores how relevant
each article is to each company with a local LLM
([Qwen3 8B](https://ollama.com/library/qwen3) running in
[Ollama](https://ollama.com)). Relevant articles then go to a larger LLM on
[Groq](https://groq.com), which rates the likely effect on the stock of every
listed company the article affects. A React frontend shows the results, and an
agent answers questions about the news from the stored articles.

![The agent answering "Why might NVDA be moving lately?", citing the articles it used](docs/agent-chat.png)

![NVIDIA articles sorted by biggest likely impact on the stock, with the other companies each article moves](docs/impact-view.png)

## Highlights

- **Two-stage scoring.** A small local model scores every article first, so
  only the relevant ones go to the larger hosted model.
- **Catches made-up tickers.** Every ticker the LLM names is checked against
  Finnhub, and the company name has to match too. That caught the model giving
  ANTH (Anthera Pharmaceuticals) for Anthropic.
- **Agentic RAG.** The agent picks which articles to retrieve with tool calls,
  answers only from them, and cites its sources.
- **Measured, not assumed.** Qwen was compared with a second relevance model
  on ~1,200 articles before it was chosen.
- **Works within free tiers.** Impact answers are cached to a file, and the
  agent uses a separate model with its own daily token limit.

## How it fits together

```mermaid
flowchart LR
  A[Finnhub<br/>company news] -->|ingest| B[(SQLite)]
  B <-->|relevance| C[Qwen3 8B<br/>local, Ollama]
  B <-->|stock impact| D[gpt-oss-120b<br/>Groq]
  B --> E[JSON API]
  E --> F[React frontend]
  F -->|question| G[Agent<br/>gpt-oss-20b, Groq]
  G -->|tool calls| B
```

## Pipeline

1. **Ingest:** fetch each ticker's news from Finnhub one day at a time and
   store it in `db/news.db`. Articles are deduplicated on URL and linked to
   every company they mention. The first time a company shows up, its name,
   country, exchange and industry are looked up on Finnhub.
2. **Relevance:** ask Qwen how relevant each unscored article is to each
   company, using the company's name rather than just its ticker. Qwen picks
   one of four levels, stored in `article_company.relevance` as:

   | Level | Meaning | Stored |
   |---|---|---|
   | none | not about the company | 0 |
   | mentioned | named in passing, or only about its industry | 0.33 |
   | secondary | one of several main subjects, or clearly affected | 0.67 |
   | primary | mainly about the company | 1 |

3. **Impact:** for each article that's at least `secondary` for some company,
   one call to `openai/gpt-oss-120b` on Groq lists every listed company the
   article affects and rates the likely effect on its stock: strongly
   negative, negative, neutral, positive or strongly positive. These are
   stored in `article_company.impact` as -1, -0.5, 0, 0.5 and 1. Companies it
   names that aren't in the database yet are added, but only if Finnhub knows
   the ticker **and** Finnhub's company name matches the name the LLM gave.
   That second check catches real tickers that belong to another company
   (the LLM once gave ANTH, Anthera Pharmaceuticals, for Anthropic). The
   prompt also tells the model to copy tickers from the article where it can.
   `articles.impact_scored_at` marks an article as done.

   Every answer is also saved to `data/impact_results.jsonl`, keyed by article
   URL. If the database is wiped and the articles are fetched again, the next
   impact run puts the saved answers back without calling Groq.

Each relevance model can also write to its own column (`relevance_qwen`,
`relevance_jeff`), so models can be compared on the same articles. In a test
on ~1,200 articles, Qwen clearly beat [Jeff](https://github.com/firelex/jeff):
Jeff's `passage-relevant` model is built for question answering and scored
articles plainly about a company (e.g. "Can Microsoft Stock Hit $680?") near 0.
Jeff is kept as an optional extra; see [Optional: Jeff](#optional-jeff).

After the impact step, `main.py` scores relevance once more for the
article-company links the impact step added.

## Agent

`pipeline/agent.py` answers questions about the stored news with
`openai/gpt-oss-20b` on Groq, using tool calling (a form of agentic RAG: the
model picks what to retrieve, then answers only from what it got back). It has
two tools:

| Tool | Returns | Used for |
|---|---|---|
| `get_recent_articles` | A company's newest articles that are at least `secondary` relevant | "What's happening with X lately?" |
| `get_impactful_articles` | A company's articles with the strongest likely stock effect, either way | "Why might X be moving?" |

The loop: send the question and the tool definitions; if the model asks for a
tool, run the SQL query and send the articles back; repeat until it answers
(at most 6 steps). The system prompt explains what the relevance and impact
scores mean, gives the current time and the tracked companies by name, and
asks for a short answer that cites its articles. The agent sees only news, not
prices, so it's told to say what *may* explain a move, never what caused it.

It uses a different model than the impact step because each Groq model has
its own daily token limit, so the agent keeps working after an impact run has
used up the 120b model's budget.

## Layout

```
main.py                 runs the whole pipeline
config/defaults.json    tickers and tunable settings
pipeline/
  config.py             loads config/defaults.json
  fetch_news.py         Finnhub API calls
  ingest_news.py        day-by-day backfill into the database
  database_operations.py
  relevance/
    score_relevance.py  Qwen scorer used by main.py (shared relevance column)
    common.py           database helpers shared by the models
    models/
      qwen_relevance.py Qwen scores into relevance_qwen
      jeff_relevance.py Jeff scores into relevance_jeff (optional)
  score_impact.py       impact scoring through Groq
  agent.py              question-answering agent (Groq tool calling)
  api.py                JSON API for the frontend, including /api/ask for the agent
frontend/               React app that shows articles, relevance and impact
  src/AskAgent.jsx      the "Ask about the news" box
data/impact_results.jsonl  saved impact answers (survives a database wipe)
db_schema/schema.sql    table definitions
db/news.db              the database (not in git)
```

## Setup

### 1. Python

Needs [Python 3.13+](https://www.python.org/downloads/). From the project
folder:

```powershell
python -m venv venv
.\venv\Scripts\pip install requests
```

### 2. Finnhub API key (free)

1. Sign up at **https://finnhub.io/register** (no credit card needed).
2. Copy your API key from the [dashboard](https://finnhub.io/dashboard).
3. Save it as an environment variable:

```powershell
setx FINNHUB_API_KEY "your-key"
```

`setx` saves it permanently but only for terminals opened **afterwards**, so
close and reopen your terminal app (the whole app, not just a tab). To set it
for the current terminal only, use `$env:FINNHUB_API_KEY = "your-key"`.

Every step needs this key set, including scoring, because the database code
imports the Finnhub module.

The free plan allows 60 calls a minute and about a year of company-news
history. The real-time news stream is premium-only and not used here.

### 3. Ollama and Qwen (local, free)

1. Download and install Ollama: **https://ollama.com/download**
   (Windows, macOS and Linux). It runs in the background and serves models on
   http://localhost:11434.
2. Open a **new** terminal (so the `ollama` command is found) and download the
   model, about 5 GB:

```powershell
ollama pull qwen3:8b
```

3. Check it's there:

```powershell
ollama list
```

Qwen3 8B runs best on a GPU with 8 GB of VRAM or more. It also runs on the CPU,
just much slower. If your machine is smaller, try
[`qwen3:4b`](https://ollama.com/library/qwen3) and set `relevance.model` in
`config/defaults.json` to match.

### 4. Groq API key (for the impact step)

1. Sign up at **https://console.groq.com** (free tier available).
2. Create a key at **https://console.groq.com/keys**.
3. Save it:

```powershell
setx GROQ_API_KEY "your-key"
```

Running ingest or relevance scoring on their own doesn't need this key, but
`main.py` and the agent do.

The free tier has a daily token limit per model (200K tokens for
`gpt-oss-120b` at the time of writing, about 300 articles). It refills
gradually rather than at midnight. When it's used up, the impact step stops
cleanly and the rest is picked up on a later run.

## Running

Run the whole pipeline (ingest, relevance, then impact) from the project
folder:

```powershell
.\venv\Scripts\python main.py
```

Check `ingest.days` in `config/defaults.json` first: it fetches that many days
back **plus today**, and every new article is scored by Qwen (roughly 100
articles a minute on an 8 GB GPU). `0` fetches today only.

Or run one step on its own. Use `-m` so the `pipeline` imports resolve:

```powershell
.\venv\Scripts\python -m pipeline.ingest_news
```

```powershell
.\venv\Scripts\python -m pipeline.relevance.score_relevance
```

```powershell
.\venv\Scripts\python -m pipeline.score_impact
```

The impact step analyses up to `impact.max_articles_per_run` articles (`null`,
the default, means all of them). Add `all` to analyse every relevant article
whatever the setting:

```powershell
.\venv\Scripts\python -m pipeline.score_impact all
```

Ask the agent a question in the terminal:

```powershell
.\venv\Scripts\python -m pipeline.agent
```

Every step is safe to re-run: stored articles are skipped, and only unscored
or unanalysed rows are processed.

To score into a model's own column instead (for comparing models):

```powershell
.\venv\Scripts\python -m pipeline.relevance.models.qwen_relevance
```

## Frontend

A React app that lists each company's articles by relevance level, with the
likely impact on the company's stock and on the other companies each article
moves. Only companies with more than 20 articles get a tab. It needs [Node.js](https://nodejs.org) (the LTS
version). Install the app's packages once:

```powershell
npm --prefix frontend install
```

Then run the API and the app, each in its own terminal:

```powershell
.\venv\Scripts\python -m pipeline.api
```

```powershell
npm --prefix frontend run dev
```

Open http://localhost:5173. The API serves the database read-only on
http://127.0.0.1:8000 (`/api/companies`, `/api/articles?ticker=NVDA`), and the
app reaches it through Vite's proxy. Set `API_URL` before `npm run dev` to use
an API on another address.

The "Ask about the news" box at the top posts to `/api/ask`, which runs the
agent. Only that endpoint needs `GROQ_API_KEY` (and `FINNHUB_API_KEY`); the
agent is loaded on the first question, so the rest of the page works without
them. The agent can only look up the companies in `tickers`, even though other
companies may have a tab.

## Configuration

Edit `config/defaults.json`:

| Setting | Meaning |
|---|---|
| `tickers` | Companies to fetch news for |
| `ingest.days` | How many days back to fetch, plus today (`0` = today only) |
| `ingest.seconds_between_calls` | Pause between Finnhub calls (free tier: 60 calls/minute) |
| `ingest.max_retries` | Retries when Finnhub rate-limits a call |
| `fetch.previous_days` | Default window for `get_multiple_companies` |
| `relevance.ollama_url` | Where Ollama is running (default `http://localhost:11434`) |
| `relevance.model` | Ollama model used for relevance (must be pulled first) |
| `relevance.workers` | Requests sent to Ollama at the same time |
| `relevance.save_every` | Scores are written to the database every N articles |
| `relevance.max_summary_chars` | Longer summaries are cut to this length |
| `impact.model` | Groq model for the impact step |
| `impact.reasoning_effort` | How much the impact model reasons before answering |
| `impact.timeout_seconds` | Timeout for each Groq request |
| `impact.min_relevance` | Only articles at least this relevant to some company are analysed (0.6 = secondary) |
| `impact.max_articles_per_run` | Most articles analysed per run; `null` = no cap, stop at Groq's daily limit |
| `impact.max_retries` | Retries when Groq rate-limits a call |
| `agent.model` | Groq model the agent uses (its own daily limit, separate from the impact model's) |
| `agent.reasoning_effort` | How much the agent model reasons before answering |

## Optional: Jeff

[Jeff](https://github.com/firelex/jeff) is a small local model kept for
comparison. It needs an NVIDIA GPU (or a lot of patience on the CPU) and
downloads about 2.8 GB of weights from [Hugging Face](https://huggingface.co)
on first run.

```powershell
.\venv\Scripts\pip install jeff-sdk "jeff-runtime[cuda]"
```

On Windows, pip installs the CPU-only build of PyTorch. For the GPU, replace it
with the CUDA build:

```powershell
.\venv\Scripts\pip install --force-reinstall --no-deps "torch==2.14.0" "torchvision==0.29.0" --index-url https://download.pytorch.org/whl/cu130
```

Then score into `relevance_jeff`:

```powershell
.\venv\Scripts\python -m pipeline.relevance.models.jeff_relevance
```

Jeff's `fast` backend needs Triton, which has no official Windows build, so it
runs with `backend="torch"`.
