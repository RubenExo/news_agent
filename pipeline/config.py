import json
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "defaults.json"

with open(CONFIG_PATH) as f:
    DEFAULTS = json.load(f)

TICKERS = DEFAULTS["tickers"]
INGEST = DEFAULTS["ingest"]
FETCH = DEFAULTS["fetch"]
RELEVANCE = DEFAULTS["relevance"]
IMPACT = DEFAULTS["impact"]
AGENT = DEFAULTS["agent"]  # its own model, so it has its own Groq daily token limit
