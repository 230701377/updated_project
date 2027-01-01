"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import {
  AlertCircle,
  Check,
  Copy,
  FileText,
  Loader2,
  Lock,
  RotateCcw,
  Send,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { cn } from "@/lib/utils";

type QASource = {
  contract_id?: string;
  contract_title?: string;
  clause_id?: string;
  heading?: string;
  page_number?: number;
  excerpt?: string;
  score?: number;
};

type Turn = {
  id: string;
  question: string;
  answer: string;
  sources: QASource[];
  confidence: number | null;
  status: "streaming" | "done" | "error";
  error?: string;
};

const SUGGESTIONS = [
  "Which contracts auto-renew and what is the notice period?",
  "What contracts have unlimited liability?",
  "Show me contracts with GDPR obligations.",
  "What is the highest-value contract expiring soon?",
];

async function describeError(res: Response) {
  if (res.status === 401) return "Your session has expired. Please sign in again.";
  try {
    const data = await res.json();
    const detail = data?.detail;
    if (typeof detail === "string") return detail;
    if (detail && typeof detail.message === "string") return detail.message;
    if (typeof data?.message === "string") return data.message;
    if (typeof data?.error === "string") return data.error;
  } catch {
    // Response body was not JSON.
  }
  return `The request failed (${res.status}). Please try again.`;
}

export default function QAPage() {
  const [question, setQuestion] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const scrollRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const stickToBottom = useRef(true);

  useEffect(() => {
    if (!stickToBottom.current) return;
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [turns]);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "0px";
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [question]);

  async function ask(text?: string, retryId?: string) {
    const q = (text ?? question).trim();
    if (q.length < 3 || busy) return;

    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    setQuestion("");
    setBusy(true);
    stickToBottom.current = true;
    setTurns((prev) => [
      ...prev.filter((t) => t.id !== retryId),
      { id, question: q, answer: "", sources: [], confidence: null, status: "streaming" },
    ]);

    let accumulated = "";

    const update = (patch: Partial<Turn>) =>
      setTurns((prev) => prev.map((t) => (t.id === id ? { ...t, ...patch } : t)));

    const applyEvent = (raw: string) => {
      const data = raw
        .split("\n")
        .filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).trim())
        .join("\n");
      if (!data) return;

      try {
        const parsed = JSON.parse(data) as {
          token?: unknown;
          sources?: QASource[];
          citations?: QASource[];
          confidence?: number;
          answer?: string;
        };

        const sources = Array.isArray(parsed.sources)
          ? parsed.sources
          : Array.isArray(parsed.citations)
          ? parsed.citations
          : null;

        if (sources) {
          update({
            sources,
            confidence: typeof parsed.confidence === "number" ? parsed.confidence : null,
          });
          return;
        }

        if (typeof parsed.token === "string") {
          accumulated += parsed.token;
          update({ answer: accumulated });
          return;
        }

        if (typeof parsed.answer === "string") {
          accumulated = parsed.answer;
          update({ answer: accumulated });
        }
      } catch {
        // Some servers emit the answer as plain text data lines.
        accumulated += data;
        update({ answer: accumulated });
      }
    };

    try {
      const token = localStorage.getItem("access_token") || localStorage.getItem("token");
      const res = await fetch("/api/proxy/qa/stream", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({ question: q, top_k: 5 }),
      });

      if (!res.ok) throw new Error(await describeError(res));
      if (!res.body) throw new Error("The server did not return an answer stream.");

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
        const events = buffer.split("\n\n");
        buffer = events.pop() ?? "";
        events.forEach(applyEvent);
      }

      if (buffer.trim()) applyEvent(buffer);

      update({
        status: accumulated.trim() ? "done" : "error",
        error: accumulated.trim()
          ? undefined
          : "No grounded answer was returned. Try rephrasing your question.",
      });
    } catch (err) {
      update({
        status: "error",
        error: err instanceof Error ? err.message : "Something went wrong. Please try again.",
      });
    } finally {
      setBusy(false);
    }
  }

  async function copyAnswer(turn: Turn) {
    try {
      await navigator.clipboard.writeText(turn.answer);
      setCopiedId(turn.id);
      window.setTimeout(() => setCopiedId((current) => (current === turn.id ? null : current)), 1600);
    } catch {
      // Clipboard access can be blocked by the browser.
    }
  }

  function newConversation() {
    if (busy) return;
    setTurns([]);
    setQuestion("");
    setCopiedId(null);
  }

  const canSend = question.trim().length >= 3 && !busy;

  return (
    <div className="mx-auto max-w-screen-2xl p-6 lg:p-8">
      <div className="mb-6 flex flex-wrap items-start justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-brand-600 text-white shadow-sm">
            <Sparkles className="h-5 w-5" />
          </div>
          <div>
            <h1 className="text-2xl font-semibold text-slate-900">AI Q&amp;A</h1>
            <p className="mt-0.5 text-sm text-slate-500">
              Ask grounded questions across your contract repository — every answer cites its source clause.
            </p>
          </div>
        </div>
        {turns.length > 0 && (
          <button onClick={newConversation} disabled={busy} className="btn btn-secondary">
            <RotateCcw className="h-4 w-4" />
            New conversation
          </button>
        )}
      </div>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_320px]">
        <section className="card flex h-[calc(100vh-13rem)] min-h-[560px] flex-col overflow-hidden">
          <div className="flex shrink-0 items-center justify-between gap-3 border-b border-slate-200 bg-white px-4 py-3 sm:px-5">
            <div className="flex items-center gap-2.5">
              <div className="relative">
                <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-brand-600 text-white">
                  <Sparkles className="h-4 w-4" />
                </div>
                <span className="absolute -bottom-0.5 -right-0.5 h-2.5 w-2.5 rounded-full border-2 border-white bg-emerald-500" />
              </div>
              <div>
                <div className="text-sm font-semibold text-slate-900">Contract Copilot</div>
                <div className="text-[11px] text-slate-500">RAG search · clause-level citations</div>
              </div>
            </div>
            <div className="hidden items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] font-medium text-slate-600 sm:flex">
              <Lock className="h-3 w-3" />
              Authorized contracts only
            </div>
          </div>

          <div
            ref={scrollRef}
            onScroll={() => {
              const el = scrollRef.current;
              if (!el) return;
              stickToBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
            }}
            aria-live="polite"
            className="flex-1 space-y-6 overflow-y-auto bg-slate-50/70 px-4 py-6 sm:px-6"
          >
            {turns.length === 0 ? (
              <div className="flex h-full flex-col items-center justify-center px-2 py-8 text-center">
                <div className="flex h-14 w-14 items-center justify-center rounded-2xl border border-brand-100 bg-brand-50 text-brand-600">
                  <Sparkles className="h-6 w-6" />
                </div>
                <h2 className="mt-4 text-lg font-semibold text-slate-900">Ask across your contract portfolio</h2>
                <p className="mt-1.5 max-w-md text-sm leading-relaxed text-slate-500">
                  Get answers grounded in your authorized contracts, with the exact clause and page cited for every claim.
                </p>
                <div className="mt-7 grid w-full max-w-xl gap-2 sm:grid-cols-2">
                  {SUGGESTIONS.map((s) => (
                    <button
                      key={s}
                      onClick={() => ask(s)}
                      disabled={busy}
                      className="group flex items-start gap-2.5 rounded-xl border border-slate-200 bg-white px-3.5 py-3 text-left text-xs leading-relaxed text-slate-600 shadow-sm transition hover:border-brand-200 hover:bg-brand-50/40 hover:text-slate-800 disabled:opacity-50"
                    >
                      <Sparkles className="mt-0.5 h-3.5 w-3.5 shrink-0 text-brand-400" />
                      <span>{s}</span>
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              turns.map((turn) => (
                <div key={turn.id} className="space-y-3">
                  <div className="flex justify-end">
                    <div className="max-w-[85%] rounded-2xl rounded-br-md bg-brand-600 px-4 py-2.5 text-sm leading-relaxed text-white shadow-sm">
                      {turn.question}
                    </div>
                  </div>

                  <div className="flex gap-3">
                    <div className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-brand-100 bg-brand-50 text-brand-600">
                      <Sparkles className="h-4 w-4" />
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="mb-1.5 flex flex-wrap items-center gap-2">
                        <span className="text-xs font-semibold text-slate-700">Contract Copilot</span>
                        {turn.confidence !== null && turn.status !== "error" && (
                          <ConfidenceBadge value={turn.confidence} />
                        )}
                        {turn.status === "done" && turn.answer && (
                          <button
                            onClick={() => copyAnswer(turn)}
                            className="ml-auto inline-flex items-center gap-1 rounded-md px-1.5 py-1 text-[11px] font-medium text-slate-500 transition hover:bg-slate-200/60 hover:text-slate-700"
                          >
                            {copiedId === turn.id ? (
                              <Check className="h-3.5 w-3.5 text-emerald-600" />
                            ) : (
                              <Copy className="h-3.5 w-3.5" />
                            )}
                            {copiedId === turn.id ? "Copied" : "Copy"}
                          </button>
                        )}
                      </div>

                      <div
                        className={cn(
                          "rounded-2xl rounded-tl-md border p-4 shadow-sm",
                          turn.status === "error"
                            ? "border-rose-200 bg-rose-50/70"
                            : "border-slate-200 bg-white"
                        )}
                      >
                        {turn.status === "error" ? (
                          <div className="flex items-start gap-2.5">
                            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-500" />
                            <div className="min-w-0">
                              <p className="text-sm font-medium text-rose-800">Couldn&apos;t get an answer</p>
                              <p className="mt-0.5 text-xs leading-relaxed text-rose-700">{turn.error}</p>
                              <button
                                onClick={() => ask(turn.question, turn.id)}
                                disabled={busy}
                                className="mt-2 text-xs font-semibold text-rose-700 underline underline-offset-2 hover:text-rose-800 disabled:opacity-50"
                              >
                                Try again
                              </button>
                            </div>
                          </div>
                        ) : turn.answer ? (
                          <AnswerText text={turn.answer} streaming={turn.status === "streaming"} />
                        ) : (
                          <span className="flex items-center gap-2.5 text-sm text-slate-500">
                            <TypingDots />
                            Searching your contracts…
                          </span>
                        )}

                        {turn.sources.length > 0 && (
                          <div className="mt-4 border-t border-slate-100 pt-4">
                            <div className="mb-2.5 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                              <FileText className="h-3.5 w-3.5" />
                              Sources · {turn.sources.length}
                            </div>
                            <div className="space-y-2">
                              {turn.sources.map((source, index) => (
                                <SourceCard key={`${turn.id}-${index}`} source={source} index={index} />
                              ))}
                            </div>
                          </div>
                        )}
                      </div>
                    </div>
                  </div>
                </div>
              ))
            )}
          </div>

          <div className="shrink-0 border-t border-slate-200 bg-white p-3 sm:p-4">
            <div className="rounded-xl border border-slate-200 bg-white p-2 shadow-sm transition focus-within:border-brand-300 focus-within:ring-2 focus-within:ring-brand-500/10">
              <textarea
                ref={textareaRef}
                rows={1}
                maxLength={1000}
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    ask();
                  }
                }}
                placeholder="Ask a question about your contracts…"
                className="w-full resize-none border-0 bg-transparent px-1.5 py-1.5 text-sm leading-relaxed text-slate-900 placeholder:text-slate-400 focus:outline-none focus:ring-0"
              />
              <div className="flex items-center justify-between gap-3 px-1">
                <span className="flex items-center gap-1.5 text-[11px] text-slate-400">
                  <ShieldCheck className="h-3 w-3" />
                  Answers are grounded and cited
                </span>
                <button
                  onClick={() => ask()}
                  disabled={!canSend}
                  className="btn btn-primary h-9 px-4 shadow-sm"
                >
                  {busy ? (
                    <>
                      <Loader2 className="h-4 w-4 animate-spin" />
                      Searching…
                    </>
                  ) : (
                    <>
                      <Send className="h-4 w-4" />
                      Ask
                    </>
                  )}
                </button>
              </div>
            </div>
            <p className="mt-2 px-1 text-[11px] text-slate-400">
              Enter to send · Shift + Enter for a new line. Verify important details against the cited clause.
            </p>
          </div>
        </section>

        <aside className="hidden flex-col gap-4 lg:flex">
          <div className="card p-5">
            <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
              <Sparkles className="h-4 w-4 text-brand-500" />
              Suggested questions
            </div>
            <div className="mt-3 space-y-1">
              {SUGGESTIONS.map((s) => (
                <button
                  key={s}
                  onClick={() => ask(s)}
                  disabled={busy}
                  className="w-full rounded-lg border border-transparent px-2.5 py-2 text-left text-xs leading-relaxed text-slate-600 transition hover:border-slate-200 hover:bg-slate-50 hover:text-slate-800 disabled:opacity-50"
                >
                  {s}
                </button>
              ))}
            </div>
          </div>

          <div className="card p-5">
            <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
              <ShieldCheck className="h-4 w-4 text-brand-500" />
              Grounded &amp; private
            </div>
            <ul className="mt-3 space-y-3 text-xs leading-relaxed text-slate-600">
              <li className="flex gap-2">
                <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-500" />
                Every answer links the contract, clause and page it came from.
              </li>
              <li className="flex gap-2">
                <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-500" />
                Search is limited to contracts you are authorized to view.
              </li>
              <li className="flex gap-2">
                <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-500" />
                Questions are audit-logged and never leave your repository.
              </li>
            </ul>
          </div>
        </aside>
      </div>
    </div>
  );
}

function ConfidenceBadge({ value }: { value: number }) {
  const pct = Math.round(Math.min(1, Math.max(0, value)) * 100);
  const tone =
    pct >= 85
      ? { cls: "border-emerald-200 bg-emerald-50 text-emerald-700", dot: "bg-emerald-500" }
      : pct >= 60
      ? { cls: "border-amber-200 bg-amber-50 text-amber-700", dot: "bg-amber-500" }
      : { cls: "border-rose-200 bg-rose-50 text-rose-700", dot: "bg-rose-500" };

  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[10px] font-semibold",
        tone.cls
      )}
    >
      <span className={cn("h-1.5 w-1.5 rounded-full", tone.dot)} />
      {pct}% confidence
    </span>
  );
}

function SourceCard({ source, index }: { source: QASource; index: number }) {
  const score = typeof source.score === "number" ? Math.min(1, Math.max(0, source.score)) : null;
  const clause = source.heading || source.clause_id?.slice(0, 8) || "—";

  const body = (
    <>
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 items-center gap-1.5 text-xs font-medium text-slate-800">
          <span className="flex h-4 w-4 shrink-0 items-center justify-center rounded bg-slate-100 text-[10px] font-semibold text-slate-500">
            {index + 1}
          </span>
          <FileText className="h-3 w-3 shrink-0 text-slate-400" />
          <span className="truncate">{source.contract_title || "Contract"}</span>
        </div>
        {score !== null && (
          <span className="shrink-0 text-[10px] font-medium text-slate-500">
            {Math.round(score * 100)}% match
          </span>
        )}
      </div>

      <div className="mt-1 pl-5 text-[11px] text-slate-500">
        Clause {clause}
        {source.page_number != null ? ` · Page ${source.page_number}` : ""}
      </div>

      {source.excerpt && (
        <p className="mt-2 line-clamp-3 border-l-2 border-slate-200 pl-2.5 text-xs italic leading-relaxed text-slate-600">
          &ldquo;{source.excerpt}&rdquo;
        </p>
      )}

      {score !== null && (
        <div className="mt-2.5 h-1 w-full overflow-hidden rounded-full bg-slate-100">
          <div className="h-full rounded-full bg-brand-500" style={{ width: `${Math.round(score * 100)}%` }} />
        </div>
      )}
    </>
  );

  if (source.contract_id) {
    return (
      <Link
        href={`/contracts/${source.contract_id}`}
        className="block rounded-lg border border-slate-200 bg-white p-3 transition hover:border-brand-200 hover:bg-brand-50/30"
      >
        {body}
      </Link>
    );
  }

  return <div className="rounded-lg border border-slate-200 bg-white p-3">{body}</div>;
}

function AnswerText({ text, streaming }: { text: string; streaming?: boolean }) {
  const blocks = text.split(/\n{2,}/).filter((block) => block.trim().length > 0);

  return (
    <div className="space-y-3 text-[15px] leading-7 text-slate-800">
      {blocks.map((block, blockIndex) => {
        const lines = block.split("\n").filter((line) => line.trim().length > 0);
        const isLast = blockIndex === blocks.length - 1;
        const caret = streaming && isLast ? <Caret /> : null;
        const isBullet = lines.every((line) => /^\s*[-*•]\s+/.test(line));
        const isOrdered = lines.every((line) => /^\s*\d+[.)]\s+/.test(line));

        if (isBullet) {
          return (
            <ul key={blockIndex} className="list-disc space-y-1.5 pl-5 marker:text-brand-400">
              {lines.map((line, lineIndex) => (
                <li key={lineIndex}>
                  <Inline text={line.replace(/^\s*[-*•]\s+/, "")} />
                </li>
              ))}
              {caret && <li className="list-none">{caret}</li>}
            </ul>
          );
        }

        if (isOrdered) {
          return (
            <ol key={blockIndex} className="list-decimal space-y-1.5 pl-5 marker:text-brand-400">
              {lines.map((line, lineIndex) => (
                <li key={lineIndex}>
                  <Inline text={line.replace(/^\s*\d+[.)]\s+/, "")} />
                </li>
              ))}
              {caret && <li className="list-none">{caret}</li>}
            </ol>
          );
        }

        return (
          <p key={blockIndex} className="whitespace-pre-line">
            <Inline text={block} />
            {caret}
          </p>
        );
      })}
    </div>
  );
}

function Inline({ text }: { text: string }) {
  const parts = text.split(/(\*\*[^*\n]+\*\*|`[^`\n]+`)/g);

  return (
    <>
      {parts.map((part, index) => {
        if (part.startsWith("**") && part.endsWith("**")) {
          return (
            <strong key={index} className="font-semibold text-slate-900">
              {part.slice(2, -2)}
            </strong>
          );
        }
        if (part.startsWith("`") && part.endsWith("`")) {
          return (
            <code key={index} className="rounded bg-slate-100 px-1 py-0.5 text-[13px] text-slate-700">
              {part.slice(1, -1)}
            </code>
          );
        }
        return <span key={index}>{part}</span>;
      })}
    </>
  );
}

function Caret() {
  return <span className="ml-0.5 inline-block h-4 w-0.5 translate-y-0.5 animate-pulse rounded bg-brand-500" />;
}

function TypingDots() {
  return (
    <span className="flex items-center gap-1">
      {[0, 150, 300].map((delay) => (
        <span
          key={delay}
          className="h-1.5 w-1.5 animate-bounce rounded-full bg-slate-400"
          style={{ animationDelay: `${delay}ms` }}
        />
      ))}
    </span>
  );
}
