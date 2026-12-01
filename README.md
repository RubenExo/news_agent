# news_agent

Pulls company news from Finnhub, stores it in SQLite, and scores how relevant
each article is to each company with a small local model
([Jeff](https://github.com/firelex/jeff)). Highly relevant articles are meant
to go on to a stronger model for impact analysis (not built yet).

## Pipeline

1. **Ingest:** fetch each ticker's news from Finnhub one day at a time and
   store it in `db/news.db`. Articles are deduplicated on URL and linked to
   every company they mention.
2. **Relevance:** score every unscored article/company pair with Jeff's
   `passage-relevant` model. The score is `P(yes) + 0.5 × P(partly)`, from 0
   to 1, and is saved in `article_company.relevance`. The summary is scored,
   or the headline when the summary is empty or too long.
3. **Impact (planned):** send articles above a relevance threshold to an LLM
   API with company context.

## Layout

```
main.py                 runs the whole pipeline
config/defaults.json    tickers and tunable settings
pipeline/
  config.py             loads config/defaults.json
  fetch_news.py         Finnhub API calls
  ingest_news.py        day-by-day backfill into the database
  database_operations.py
  score_relevance.py    Jeff relevance scoring
  api.py                read-only JSON API for the frontend
frontend/               React app that shows articles and their relevance
db_schema/schema.sql    table definitions
db/news.db              the database (not in git)
```

## Setup

Needs Python 3.13+ and a free [Finnhub](https://finnhub.io) API key. Jeff runs
on an NVIDIA GPU, or on the CPU (much slower).

```powershell
python -m venv venv
.\venv\Scripts\pip install requests jeff-sdk "jeff-runtime[cuda]"
```

On Windows, pip installs the CPU-only build of PyTorch. For the GPU, replace it
with the CUDA build:

```powershell
.\venv\Scripts\pip install --force-reinstall --no-deps "torch==2.14.0" "torchvision==0.29.0" --index-url https://download.pytorch.org/whl/cu130
```

Set your Finnhub key which can be obtained for free at https://finnhub.io/register:

```powershell
$env:FINNHUB_API_KEY = "your-key"
```

The first run downloads Jeff's model weights from Hugging Face (about 2 GB).

## Running

Run the whole pipeline from the project folder:

```powershell
.\venv\Scripts\python main.py
```

Or run one step on its own. Use `-m` so the `pipeline` imports resolve:

```powershell
.\venv\Scripts\python -m pipeline.ingest_news
.\venv\Scripts\python -m pipeline.score_relevance
```

Both steps are safe to re-run: stored articles are skipped, and only unscored
rows are scored.

## Frontend

A React app that lists each company's articles by relevance, with a slider to
hide low-scoring ones. It needs Node.js. Install it once:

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
app reaches it through Vite's proxy.

## Configuration

Edit `config/defaults.json`:

| Setting | Meaning |
|---|---|
| `tickers` | Companies to fetch news for |
| `ingest.days` | How many days back to fetch |
| `ingest.seconds_between_calls` | Pause between Finnhub calls (free tier: 60 calls/minute) |
| `ingest.max_retries` | Retries when Finnhub rate-limits a call |
| `fetch.previous_days` | Default window for `get_multiple_companies` |
| `relevance.backend` | Jeff engine: `torch` (GPU or CPU). `fast` needs Triton, which has no official Windows build |
| `relevance.max_batch` | Inputs per Jeff call (Jeff's maximum is 256) |
| `relevance.max_summary_chars` | Longer summaries are scored by their headline instead |
| `relevance.partly_weight` | How much a "partly" answer counts toward the score |
