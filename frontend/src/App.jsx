import { useEffect, useMemo, useState } from "react";

const BINS = 20;

const timeFormat = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
const dateFormat = new Intl.DateTimeFormat("en", { day: "numeric", month: "short" });

function when(unixSeconds) {
  const hours = (unixSeconds * 1000 - Date.now()) / 36e5;
  if (hours > -1) return timeFormat.format(Math.round(hours * 60), "minute");
  if (hours > -24) return timeFormat.format(Math.round(hours), "hour");
  return dateFormat.format(new Date(unixSeconds * 1000));
}

async function getJson(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`${url} returned ${response.status}`);
  return response.json();
}

export default function App() {
  const [companies, setCompanies] = useState([]);
  const [ticker, setTicker] = useState(null);
  const [articles, setArticles] = useState([]);
  const [threshold, setThreshold] = useState(0.5);
  const [sort, setSort] = useState("relevance");
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    getJson("/api/companies")
      .then((rows) => {
        setCompanies(rows);
        setTicker(rows[0]?.ticker ?? null);
        if (!rows.length) setLoading(false);
      })
      .catch(() => {
        setError("Can't reach the API. Start it from the project folder with: python -m pipeline.api");
        setLoading(false);
      });
  }, []);

  useEffect(() => {
    if (!ticker) return;
    setLoading(true);
    getJson(`/api/articles?ticker=${ticker}`)
      .then(setArticles)
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  }, [ticker]);

  const bins = useMemo(() => {
    const counts = Array(BINS).fill(0);
    for (const a of articles) {
      if (a.relevance == null) continue;
      counts[Math.min(BINS - 1, Math.floor(a.relevance * BINS))] += 1;
    }
    return counts;
  }, [articles]);

  const shown = useMemo(() => {
    const kept = articles.filter((a) => a.relevance != null && a.relevance >= threshold);
    if (sort === "newest") kept.sort((a, b) => b.published_at - a.published_at);
    return kept;
  }, [articles, threshold, sort]);

  const unscored = articles.filter((a) => a.relevance == null).length;
  const tallest = Math.max(1, ...bins);

  return (
    <div className="page">
      <header className="masthead">
        <h1>News relevance</h1>
        <p>How closely each article is about the company, scored by Jeff from 0 to 1.</p>
      </header>

      {error && <p className="notice">{error}</p>}

      {companies.length > 0 && (
        <nav className="tickers" role="tablist" aria-label="Company">
          {companies.map((c) => (
            <button
              key={c.ticker}
              role="tab"
              aria-selected={c.ticker === ticker}
              className="ticker"
              onClick={() => setTicker(c.ticker)}
            >
              <span className="ticker-symbol">{c.ticker}</span>
              <span className="ticker-count">{c.articles.toLocaleString()} articles</span>
            </button>
          ))}
        </nav>
      )}

      {ticker && (
        <section className="filter" aria-label="Relevance filter">
          <div className="histogram" aria-hidden="true">
            {bins.map((count, i) => (
              <div
                key={i}
                className={i / BINS >= threshold - 1e-9 ? "bar on" : "bar"}
                // square root, so the few high-relevance articles still show up
                style={{ height: `${Math.sqrt(count / tallest) * 100}%` }}
              />
            ))}
          </div>
          <input
            className="slider"
            type="range"
            min="0"
            max="1"
            step="0.05"
            value={threshold}
            onChange={(e) => setThreshold(Number(e.target.value))}
            aria-label="Minimum relevance"
          />
          <div className="filter-row">
            <p className="filter-summary">
              <strong>{shown.length.toLocaleString()}</strong> of {articles.length.toLocaleString()} articles
              score {threshold.toFixed(2)} or higher
              {unscored > 0 && <>, {unscored} not scored yet</>}
            </p>
            <div className="sort" role="group" aria-label="Sort">
              <button aria-pressed={sort === "relevance"} onClick={() => setSort("relevance")}>
                Most relevant
              </button>
              <button aria-pressed={sort === "newest"} onClick={() => setSort("newest")}>
                Newest
              </button>
            </div>
          </div>
        </section>
      )}

      {!loading && !error && companies.length === 0 && (
        <p className="notice">No articles yet. Run python main.py to fetch and score some.</p>
      )}

      {!loading && ticker && shown.length === 0 && articles.length > 0 && (
        <p className="notice">No articles score {threshold.toFixed(2)} or higher. Lower the slider to see more.</p>
      )}

      <ol className="articles">
        {shown.map((a) => (
          <li key={a.id} className="article">
            <div className="score">
              <span className="score-value">{a.relevance.toFixed(2)}</span>
              <span className="score-track">
                <span className="score-fill" style={{ width: `${a.relevance * 100}%` }} />
              </span>
            </div>
            <div className="body">
              <a className="headline" href={a.url} target="_blank" rel="noreferrer">
                {a.headline}
              </a>
              {a.summary && a.summary !== a.headline && <p className="summary">{a.summary}</p>}
              <p className="meta">
                <span>{a.source}</span>
                <time dateTime={new Date(a.published_at * 1000).toISOString()}>{when(a.published_at)}</time>
              </p>
            </div>
          </li>
        ))}
      </ol>
    </div>
  );
}
