import { useState } from "react";

// How each tool call is described under the answer.
const TOOL_LABELS = {
  get_recent_articles: "newest",
  get_impactful_articles: "most impactful",
};

const EXAMPLES = ["Why might NVDA be moving lately?", "What's the latest news on Microsoft?"];

// The agent answers in Markdown. This handles the parts it uses (paragraphs,
// "- " lists, **bold**) as React elements, so no HTML from the model is ever
// put into the page.
function inline(text) {
  return text.split(/(\*\*[^*]+\*\*)/g).map((part, i) =>
    part.startsWith("**") && part.endsWith("**") ? <strong key={i}>{part.slice(2, -2)}</strong> : part
  );
}

function Answer({ text }) {
  const blocks = [];
  for (const line of text.split("\n")) {
    const item = line.match(/^\s*(?:[-*•]|\d+\.)\s+(.*)/);
    const last = blocks[blocks.length - 1];
    if (item) {
      if (last?.type === "list") last.items.push(item[1]);
      else blocks.push({ type: "list", items: [item[1]] });
    } else if (line.trim()) {
      blocks.push({ type: "p", text: line });
    }
  }
  return blocks.map((block, i) =>
    block.type === "list" ? (
      <ul key={i}>
        {block.items.map((item, j) => (
          <li key={j}>{inline(item)}</li>
        ))}
      </ul>
    ) : (
      <p key={i}>{inline(block.text)}</p>
    )
  );
}

export default function AskAgent() {
  const [question, setQuestion] = useState("");
  const [asked, setAsked] = useState(null);
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  async function ask(text) {
    const q = text.trim();
    if (!q || busy) return;
    setBusy(true);
    setAsked(q);
    setResult(null);
    setError(null);
    try {
      const response = await fetch("/api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: q }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error ?? `The API returned ${response.status}`);
      setResult(data);
    } catch (e) {
      setError(e.message === "Failed to fetch" ? "Can't reach the API." : e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="ask" aria-label="Ask the agent">
      <form
        className="ask-form"
        onSubmit={(e) => {
          e.preventDefault();
          ask(question);
        }}
      >
        <label htmlFor="ask-input" className="visually-hidden">
          Ask about the news
        </label>
        <input
          id="ask-input"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="Ask about the news, e.g. why might AMD be moving?"
          maxLength={1000}
          autoComplete="off"
        />
        <button type="submit" disabled={busy || !question.trim()}>
          {busy ? "Thinking…" : "Ask"}
        </button>
      </form>

      {!asked && (
        <p className="ask-examples">
          Try:{" "}
          {EXAMPLES.map((example) => (
            <button
              key={example}
              type="button"
              onClick={() => {
                setQuestion(example);
                ask(example);
              }}
            >
              {example}
            </button>
          ))}
        </p>
      )}

      <div aria-live="polite">
        {busy && <p className="ask-status">Looking through the articles…</p>}
        {error && <p className="ask-error">{error}</p>}
        {result && (
          <div className="ask-result">
            <p className="ask-question">{asked}</p>
            <div className="ask-answer">
              <Answer text={result.answer ?? ""} />
            </div>
            {result.tools.length > 0 && (
              <p className="ask-tools">
                Looked at:{" "}
                {result.tools
                  .map((t) => `${t.args.limit ?? 10} ${TOOL_LABELS[t.name] ?? t.name} ${t.args.ticker ?? ""} articles`)
                  .join(", ")}
              </p>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
