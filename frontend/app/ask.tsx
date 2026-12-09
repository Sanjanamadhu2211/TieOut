"use client";

import dynamic from "next/dynamic";
import { useRef, useState } from "react";
import type { Answer, ClaimSegment, PdfTarget } from "./types";

// pdf.js touches browser APIs, so load the panel on the client only.
const PdfPanel = dynamic(() => import("./pdf-panel"), { ssr: false });

const EXAMPLES = [
  "What was Infosys total revenue for the year ended 31 March 2024?",
  "What was TCS net profit for the year ended 31 March 2024?",
  "How much revenue did Infosys earn in FY2023?",
  "What was TCS total revenue in FY2024?",
];

const STEP_LABELS: Record<string, string> = {
  get_facts: "Looking up figures…",
  search_docs: "Reading filings…",
  calculate: "Calculating…",
};

function badgeText(answer: Answer) {
  if (answer.verdict === "unverified") return "Could not verify";
  if (answer.verdict === "not_found") return "Not found";
  return answer.segments.some((segment) => segment.type === "claim")
    ? "Verified"
    : "From filing text";
}

function errorText(code: string | null, retryAfter: string | null) {
  switch (code) {
    case "invalid_question":
      return "That question was not accepted. Enter between 1 and 500 characters and try again.";
    case "too_large":
      return "That question is too long. Keep it under 500 characters and try again.";
    case "rate_limited": {
      const seconds = retryAfter ? Number(retryAfter) : NaN;
      return Number.isFinite(seconds) && seconds > 0
        ? `Too many questions. Please wait ${seconds} seconds and try again.`
        : "Too many questions. Please wait a moment and try again.";
    }
    case "daily_limit":
      return "Daily limit reached. Please try again tomorrow.";
    case "not_configured":
      return "This service is not configured yet. Please try again later.";
    case "backend_unavailable":
      return "Backend unavailable. Please try again later.";
    default:
      return "Something went wrong. Please try again.";
  }
}

function parseFrame(frame: string) {
  let event = "message";
  const dataLines: string[] = [];

  for (const rawLine of frame.split("\n")) {
    const line = rawLine.replace(/\r$/, "");
    if (!line || line.startsWith(":")) continue;
    const colon = line.indexOf(":");
    const name = colon === -1 ? line : line.slice(0, colon);
    const value = colon === -1 ? "" : line.slice(colon + 1).replace(/^ /, "");
    if (name === "event") event = value;
    else if (name === "data") dataLines.push(value);
  }

  return { event, dataText: dataLines.join("\n") };
}

export default function Ask() {
  const [question, setQuestion] = useState("");
  const [asking, setAsking] = useState(false);
  const [progress, setProgress] = useState<string | null>(null);
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [selectedClaim, setSelectedClaim] = useState<ClaimSegment | null>(null);
  const [pdfTarget, setPdfTarget] = useState<PdfTarget | null>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = question.trim();
    if (!text || asking) return;

    setAsking(true);
    setAnswer(null);
    setNotice(null);
    setSelectedClaim(null);
    setPdfTarget(null);
    setProgress("Looking up figures…");

    let receivedAnswer = false;
    let streamNotice: string | null = null;

    try {
      const response = await fetch("/api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: text }),
      });

      if (!response.ok) {
        let code: string | null = null;
        try {
          const body: unknown = await response.json();
          if (
            body &&
            typeof body === "object" &&
            "error" in body &&
            typeof body.error === "string"
          ) {
            code = body.error;
          }
        } catch {
          // Fall through to the status-based message below.
        }
        if (response.status === 502) code = "backend_unavailable";
        setNotice(errorText(code, response.headers.get("Retry-After")));
        return;
      }

      if (!response.body) throw new Error("empty stream");

      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      const handleFrame = (frame: string) => {
        const { event: name, dataText } = parseFrame(frame);
        if (!dataText) return;

        let data: unknown;
        try {
          data = JSON.parse(dataText);
        } catch {
          streamNotice = "The response could not be read. Please try again.";
          return;
        }

        if (name === "step" && data && typeof data === "object") {
          const tool =
            "tool" in data && typeof data.tool === "string" ? data.tool : "";
          setProgress(STEP_LABELS[tool] ?? "Looking up figures…");
        } else if (name === "answer") {
          setAnswer(data as Answer);
          receivedAnswer = true;
          setProgress(null);
        } else if (name === "error") {
          const message =
            data &&
            typeof data === "object" &&
            "message" in data &&
            typeof data.message === "string"
              ? data.message
              : "The service reported an error.";
          streamNotice = message;
        }
      };

      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer = (buffer + decoder.decode(value, { stream: true })).replace(
          /\r\n/g,
          "\n",
        );

        let split = buffer.indexOf("\n\n");
        while (split !== -1) {
          handleFrame(buffer.slice(0, split));
          buffer = buffer.slice(split + 2);
          split = buffer.indexOf("\n\n");
        }
      }

      buffer += decoder.decode();
      if (buffer.trim()) handleFrame(buffer);

      if (!receivedAnswer) {
        setNotice(
          streamNotice ??
            "The response ended before an answer arrived. Please try again.",
        );
      }
    } catch {
      setNotice(errorText("backend_unavailable", null));
    } finally {
      setAsking(false);
      setProgress(null);
    }
  }

  function openClaim(claim: ClaimSegment) {
    setSelectedClaim(claim);
    const withPage = claim.sources.find((source) => source.page !== null);
    if (withPage) {
      setPdfTarget({
        source: withPage.source,
        page: withPage.page,
        bbox: withPage.bbox,
      });
    } else if (claim.sources.length > 0) {
      setPdfTarget({ source: claim.sources[0].source, page: null, bbox: null });
    } else {
      setPdfTarget(null);
    }
  }

  function openPassageSource(
    source: string,
    page: number,
    bbox: PdfTarget["bbox"],
  ) {
    setPdfTarget({ source, page, bbox });
  }

  return (
    <div className={pdfTarget ? "ask-layout has-pdf" : "ask-layout"}>
      <div>
        <form onSubmit={handleSubmit} className="ask-form">
          <label htmlFor="question">Your question</label>
          <textarea
            id="question"
            data-testid="question-input"
            ref={inputRef}
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                event.currentTarget.form?.requestSubmit();
              }
            }}
            maxLength={500}
            rows={3}
            disabled={asking}
            aria-describedby="question-hint"
            placeholder="Ask about an Indian company filing, e.g. Infosys revenue in FY2024"
          />
          <div className="form-row">
            <span id="question-hint" className="muted">
              {question.length}/500 characters. Press Enter to ask.
            </span>
            <button
              type="submit"
              data-testid="submit-button"
              disabled={asking || question.trim() === ""}
            >
              Ask
            </button>
          </div>
        </form>

        <div className="examples" aria-label="Example questions">
          {EXAMPLES.map((example) => (
            <button
              key={example}
              type="button"
              data-testid="example-question"
              className="example-button"
              onClick={() => {
                setQuestion(example);
                inputRef.current?.focus();
              }}
            >
              {example}
            </button>
          ))}
        </div>

        <div aria-live="polite">
          {asking && progress ? (
            <p className="progress" data-testid="progress" role="status">
              {progress}
            </p>
          ) : null}
        </div>

        {notice ? (
          <p className="notice" role="alert" data-testid="notice">
            {notice}
          </p>
        ) : null}

        {answer ? (
          <section
            className="answer"
            data-testid="answer"
            aria-live="polite"
            aria-label="Answer"
          >
            <p className="badge" data-testid="answer-badge">
              {badgeText(answer)}
            </p>
            <div className="answer-text">
              {answer.segments.map((segment, index) =>
                segment.type === "text" ? (
                  <span key={index} className="answer-text-part">
                    {segment.text}
                  </span>
                ) : (
                  <button
                    key={segment.id + index}
                    type="button"
                    className={
                      selectedClaim?.id === segment.id
                        ? "claim-chip selected"
                        : "claim-chip"
                    }
                    data-testid="claim-chip"
                    aria-pressed={selectedClaim?.id === segment.id}
                    onClick={() => openClaim(segment)}
                  >
                    {segment.display}
                  </button>
                ),
              )}
            </div>

            {answer.passages.length > 0 ? (
              <div className="passages">
                <h2>Passages from filings</h2>
                {answer.passages.map((passage, index) => (
                  <button
                    key={index}
                    type="button"
                    className="passage"
                    data-testid="passage"
                    onClick={() =>
                      openPassageSource(
                        passage.source,
                        passage.page,
                        passage.bbox,
                      )
                    }
                  >
                    <span className="passage-head">
                      {passage.source} — page {passage.page}
                    </span>
                    <span>{passage.text}</span>
                  </button>
                ))}
              </div>
            ) : null}
          </section>
        ) : null}

        {selectedClaim ? (
          <section
            className="claim-details"
            data-testid="claim-details"
            aria-label="Claim details"
          >
            <h2>{selectedClaim.display}</h2>
            <dl>
              <div>
                <dt>Company</dt>
                <dd>{selectedClaim.company}</dd>
              </div>
              <div>
                <dt>Metric</dt>
                <dd>{selectedClaim.metric}</dd>
              </div>
              <div>
                <dt>Period</dt>
                <dd>{selectedClaim.period}</dd>
              </div>
              <div>
                <dt>Basis</dt>
                <dd>{selectedClaim.basis}</dd>
              </div>
              <div>
                <dt>Formula</dt>
                <dd>{selectedClaim.formula ?? "—"}</dd>
              </div>
            </dl>
            {selectedClaim.sources.length > 0 ? (
              <ul className="claim-sources">
                {selectedClaim.sources.map((source, index) => (
                  <li key={index}>
                    {source.source}
                    {source.page !== null ? ` — page ${source.page}` : ""}
                  </li>
                ))}
              </ul>
            ) : null}
          </section>
        ) : null}
      </div>

      {pdfTarget ? (
        <PdfPanel
          key={`${pdfTarget.source}-${pdfTarget.page ?? "none"}`}
          target={pdfTarget}
          onClose={() => setPdfTarget(null)}
        />
      ) : null}
    </div>
  );
}
