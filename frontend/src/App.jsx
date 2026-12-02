import { useEffect, useMemo, useState } from "react";
import AskAgent from "./AskAgent.jsx";

// Relevance is stored 0..1 in four steps (none, mentioned, secondary, primary).
const LEVELS = ["None", "Mentioned", "Secondary", "Primary"];
const levelOf = (relevance) => Math.round(relevance * 3);

// Impact is stored -1..1 in five steps.
const IMPACTS = {
  "-1": { label: "Strongly negative", mark: "▼▼", tone: "down" },
  "-0.5": { label: "Negative", mark: "▼", tone: "down" },
  "0": { label: "Neutral", mark: "–", tone: "flat" },
  "0.5": { label: "Positive", mark: "▲", tone: "up" },
  "1": { label: "Strongly positive", mark: "▲▲", tone: "up" },
};
const impactOf = (value) => IMPACTS[String(value)] ?? IMPACTS["0"];

// Companies with this many articles or fewer are hidden from the tabs. The impact
// step adds companies an article mentions, and most of those have only a few.
const MIN_ARTICLES = 20;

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

const SORTS = {
  relevance: { label: "Most relevant", compare: (a, b) => b.relevance - a.relevance },
  newest: { label: "Newest", compare: (a, b) => b.published_at - a.published_at },
  impact: {
    label: "Biggest impact",
    // analysed articles first, strongest impact (either way) first
    compare: (a, b) => (b.impact == null ? -1 : Math.abs(b.impact)) - (a.impact == null ? -1 : Math.abs(a.impact)),
  },
};

export default function App() {
  const [companies, setCompanies] = useState([]);
  const [ticker, setTicker] = useState(null);
  const [articles, setArticles] = useState([]);
  const [minLevel, setMinLevel] = useState(2);
  const [sort, setSort] = useState("relevance");
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    getJson("/api/companies")
      .then((rows) => {
        const shownCompanies = rows.filter((c) => c.articles > MIN_ARTICLES);
        setCompanies(shownCompanies);
        setTicker(shownCompanies[0]?.ticker ?? null);
        if (!shownCompanies.length) setLoading(false);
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

  const scored = useMemo(() => articles.filter((a) => a.relevance != null), [articles]);

  const levelCounts = useMemo(() => {
    const counts = [0, 0, 0, 0];
    for (const a of scored) counts[levelOf(a.relevance)] += 1;
    return counts;
  }, [scored]);

  const shown = useMemo(
    () => scored.filter((a) => levelOf(a.relevance) >= minLevel).sort(SORTS[sort].compare),
    [scored, minLevel, sort]
  );

  const analysed = shown.filter((a) => a.analysed).length;
  const unscored = articles.length - scored.length;
  const tallest = Math.max(1, ...levelCounts);

  return (
    <div className="page">
      <header className="masthead">
        <h1>Company news</h1>
        <p>Articles ranked by how much they're about each company, with the likely effect on its stock where analysed.</p>
      </header>

      {!error && <AskAgent />}

      {error && <p className="notice">{error}</p>}

      {companies.length > 0 && (
        <nav className="tickers" role="tablist" aria-label="Company">
          {companies.map((c) => (
            <button
              key={c.ticker}
              role="tab"
              aria-selected={c.ticker === ticker}
              className="ticker"
              title={c.company_name ?? undefined}
              onClick={() => setTicker(c.ticker)}
            >
              <span className="ticker-symbol">{c.ticker}</span>
              <span className="ticker-count">
                {c.company_name ? `${c.company_name}, ` : ""}
                {c.articles.toLocaleString()} articles
              </span>
            </button>
          ))}
        </nav>
      )}

      {ticker && (
        <section className="filter" aria-label="Relevance filter">
          <div className="levels" role="radiogroup" aria-label="Show articles at least this relevant">
            {LEVELS.map((name, level) => (
              <button
                key={name}
                role="radio"
                aria-checked={level === minLevel}
                className={level >= minLevel ? "level on" : "level"}
                onClick={() => setMinLevel(level)}
              >
                <span className="level-bar-area">
                  <span className="level-bar" style={{ height: `${Math.sqrt(levelCounts[level] / tallest) * 100}%` }} />
                </span>
                <span className="level-name">{name}</span>
                <span className="level-count">{levelCounts[level].toLocaleString()}</span>
              </button>
            ))}
          </div>
          <div className="filter-row">
            <p className="filter-summary">
              <strong>{shown.length.toLocaleString()}</strong> articles at{" "}
              {minLevel === 3 ? "primary" : `${LEVELS[minLevel].toLowerCase()} or above`}, {analysed} with impact analysed
              {unscored > 0 && <>; {unscored} not scored yet</>}
            </p>
            <div className="sort" role="group" aria-label="Sort">
              {Object.entries(SORTS).map(([key, { label }]) => (
                <button key={key} aria-pressed={sort === key} onClick={() => setSort(key)}>
                  {label}
                </button>
              ))}
            </div>
          </div>
        </section>
      )}

      {!loading && !error && companies.length === 0 && (
        <p className="notice">No articles yet. Run python main.py to fetch and score some.</p>
      )}

      {!loading && ticker && shown.length === 0 && scored.length > 0 && (
        <p className="notice">No articles at this level. Pick a lower level to see more.</p>
      )}

      <ol className="articles">
        {shown.map((a) => {
          const level = levelOf(a.relevance);
          const impact = a.impact == null ? null : impactOf(a.impact);
          const moved = a.others.filter((o) => o.impact !== 0);
          return (
            <li key={a.id} className="article">
              <div className="relevance" title={`Relevance ${a.relevance.toFixed(2)}`}>
                <span className="relevance-name">{LEVELS[level]}</span>
                <span className="relevance-meter" aria-hidden="true">
                  {[1, 2, 3].map((step) => (
                    <span key={step} className={step <= level ? "pip on" : "pip"} />
                  ))}
                </span>
              </div>
              <div className="body">
                <a className="headline" href={a.url} target="_blank" rel="noreferrer">
                  {a.headline}
                </a>
                {a.summary && a.summary !== a.headline && <p className="summary">{a.summary}</p>}
                {moved.length > 0 && (
                  <div className="others">
                    <span className="others-label">Also moves</span>
                    {moved.map((o) => {
                      const other = impactOf(o.impact);
                      return (
                        <span key={o.ticker} className={`chip ${other.tone}`} title={`${other.label} for ${o.ticker}`}>
                          {o.ticker} <span aria-hidden="true">{other.mark}</span>
                          <span className="visually-hidden">{other.label}</span>
                        </span>
                      );
                    })}
                  </div>
                )}
                <p className="meta">
                  <span>{a.source}</span>
                  <time dateTime={new Date(a.published_at * 1000).toISOString()}>{when(a.published_at)}</time>
                </p>
              </div>
              <div className="impact-col">
                {impact && (
                  <div className={`impact-badge ${impact.tone}`}>
                    <span className="impact-mark" aria-hidden="true">{impact.mark}</span>
                    <span className="impact-label">{impact.label}</span>
                    <span className="impact-for">for {ticker}</span>
                  </div>
                )}
              </div>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
