import requests
import os

from pipeline.config import IMPACT

API_KEY = os.environ["GROQ_API_KEY"]
BASE_URL = "https://api.groq.com/openai/v1"  # Groq speaks the OpenAI chat format
MODEL = IMPACT["model"]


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


if __name__ == "__main__":
    # Quick connection test: python -m pipeline.score_LLM_impact
    print(chat([{"role": "user", "content": "Reply with just the word: connected"}]))
