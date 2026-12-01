-- schema.sql
CREATE TABLE IF NOT EXISTS articles (
    id           INTEGER PRIMARY KEY,
    finnhub_id   INTEGER UNIQUE,
    url          TEXT UNIQUE NOT NULL,
    headline     TEXT NOT NULL,
    summary      TEXT NOT NULL,
    source       TEXT,
    published_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_articles_published_at ON articles(published_at);

CREATE TABLE IF NOT EXISTS article_company (
    article_id   INTEGER REFERENCES articles(id),
    company_id   INTEGER REFERENCES companies(id),
    relevance    REAL,  -- 0..1 headline relevance to this company; NULL = not scored yet
    PRIMARY KEY (article_id, company_id)
);

-- The primary key above starts with article_id, so it can't speed up
-- "all articles for company X". This index covers that direction.
CREATE INDEX IF NOT EXISTS idx_article_company_company ON article_company(company_id);

CREATE TABLE IF NOT EXISTS companies (
    id           INTEGER PRIMARY KEY,
    company_name TEXT,
    ticker       TEXT UNIQUE NOT NULL,
    -- Filled in from Finnhub's /stock/profile2; NULL = not looked up yet
    country      TEXT,
    exchange     TEXT,
    industry     TEXT
);