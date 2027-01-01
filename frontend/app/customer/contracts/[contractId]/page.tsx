"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import {
  fetchCustomerContract,
  fetchCustomerContractTracking,
  fetchCustomerContractVersions,
  fetchCustomerContractAnalysis,
  fetchCustomerContractDocument,
  submitCustomerContractResponse,
  type CustomerContractDetail,
  type CustomerTracking,
  type CustomerAnalysis,
  type CustomerVersion,
} from "@/lib/customer";
import { getErrorMessage } from "@/lib/api";
import { formatDate, formatDateTime } from "@/lib/utils";
import {
  AlertCircle,
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Circle,
  Clock,
  Download,
  FileText,
  Layers,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  XCircle,
  Send,
  MessageSquare,
} from "lucide-react";

const TABS = [
  { key: "overview", label: "Overview" },
  { key: "tracking", label: "Live Tracking" },
  { key: "ai", label: "AI Analysis" },
  { key: "clauses", label: "Clauses" },
  { key: "versions", label: "Versions" },
  { key: "document", label: "Document" },
  { key: "response", label: "Your Response" },
] as const;

type TabKey = (typeof TABS)[number]["key"];

export default function CustomerContractPage() {
  const router = useRouter();
  const params = useParams();
  const contractId = params.contractId as string;

  const [contract, setContract] = useState<CustomerContractDetail | null>(null);
  const [tracking, setTracking] = useState<CustomerTracking | null>(null);
  const [analysis, setAnalysis] = useState<CustomerAnalysis | null>(null);
  const [versions, setVersions] = useState<CustomerVersion[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [tab, setTab] = useState<TabKey>("overview");
  const [downloading, setDownloading] = useState<string | null>(null);
  const [responseNote, setResponseNote] = useState("");
  const [responseSending, setResponseSending] = useState(false);
  const [responseMessage, setResponseMessage] = useState<string | null>(null);
  const [responseError, setResponseError] = useState<string | null>(null);

  async function sendResponse() {
    const note = responseNote.trim();
    if (!note) {
      setResponseError("Write a short note before sending your response.");
      return;
    }
    setResponseSending(true);
    setResponseError(null);
    setResponseMessage(null);
    try {
      const res = await submitCustomerContractResponse(contractId, note);
      setResponseMessage(res.message || "Your response has been recorded.");
      setResponseNote("");
      load("refresh");
    } catch (err: unknown) {
      setResponseError(getErrorMessage(err, "Could not send your response"));
    } finally {
      setResponseSending(false);
    }
  }

  const load = useCallback(
    async (mode: "initial" | "refresh" = "initial") => {
      try {
        if (mode === "initial") setLoading(true);
        else setRefreshing(true);
        setError(null);

        const [contractRes, trackingRes, analysisRes, versionsRes] =
          await Promise.allSettled([
            fetchCustomerContract(contractId),
            fetchCustomerContractTracking(contractId),
            fetchCustomerContractAnalysis(contractId),
            fetchCustomerContractVersions(contractId),
          ]);

        if (contractRes.status === "rejected") {
          throw contractRes.reason;
        }
        setContract(contractRes.value);

        setTracking(trackingRes.status === "fulfilled" ? trackingRes.value : null);
        setAnalysis(analysisRes.status === "fulfilled" ? analysisRes.value : null);
        setVersions(
          versionsRes.status === "fulfilled" ? versionsRes.value.versions : []
        );
      } catch (err: unknown) {
        setError(getErrorMessage(err, "Unable to load contract details"));
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [contractId]
  );

  useEffect(() => {
    load("initial");
  }, [load]);

  async function openDocument(versionId?: string) {
    setDownloading(versionId ?? "latest");
    setNotice(null);
    try {
      const blob = await fetchCustomerContractDocument(contractId, versionId);
      const url = URL.createObjectURL(blob);
      window.open(url, "_blank", "noopener,noreferrer");
      // The new tab keeps its own reference to the blob URL.
      setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch (err: unknown) {
      setNotice(getErrorMessage(err, "Unable to open the contract document"));
    } finally {
      setDownloading(null);
    }
  }

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center text-slate-500">
        <div className="animate-spin rounded-full h-8 w-8 border-2 border-brand-600 border-t-transparent" />
      </div>
    );
  }

  if (error && !contract) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <div className="text-center">
          <div className="text-slate-500 mb-2">{error}</div>
          <button
            onClick={() => router.push("/customer/contracts")}
            className="btn btn-primary mt-4"
          >
            Back to contracts
          </button>
        </div>
      </div>
    );
  }

  const latest = contract?.latest_version ?? versions[0] ?? null;
  const riskLevel = (analysis?.risk_level ?? contract?.risk_level ?? "low").toLowerCase();

  return (
    <div className="px-6 py-8">
      <button
        onClick={() => router.push("/customer/contracts")}
        className="inline-flex items-center gap-1 text-sm text-slate-600 hover:text-slate-800 mb-4"
      >
        <ArrowLeft className="h-4 w-4" />
        Back to contracts
      </button>

      <div className="flex flex-wrap items-start justify-between gap-4 mb-6">
        <div>
          <div className="text-sm text-slate-500 font-mono mb-1">
            {contract?.contract_number}
          </div>
          <h1 className="text-2xl font-bold text-slate-900">
            {contract?.title ?? "Contract"}
          </h1>
          <div className="text-sm text-slate-500 mt-1">
            {contract?.contract_type?.replace(/_/g, " ")} ·{" "}
            {contract?.counterparty ?? "No counterparty"}
          </div>
        </div>
        <div className="flex items-center gap-3">
          <StatusBadge status={contract?.status ?? ""} />
          <RiskBadge level={riskLevel} score={analysis?.risk_score ?? contract?.risk_score} />
          <button
            onClick={() => load("refresh")}
            disabled={refreshing}
            className="inline-flex items-center gap-2 px-3 py-2 rounded-md text-sm text-slate-600 hover:bg-slate-100 disabled:opacity-50"
          >
            <RefreshCw className={`h-4 w-4 ${refreshing ? "animate-spin" : ""}`} />
            Refresh
          </button>
        </div>
      </div>

      <div className="border-b border-slate-200 mb-6 overflow-x-auto">
        <nav className="flex gap-1 min-w-max">
          {TABS.map((item) => (
            <button
              key={item.key}
              onClick={() => setTab(item.key)}
              className={`px-4 py-2.5 text-sm font-medium border-b-2 -mb-px transition-colors ${
                tab === item.key
                  ? "border-brand-600 text-brand-700"
                  : "border-transparent text-slate-500 hover:text-slate-800"
              }`}
            >
              {item.label}
              {item.key === "clauses" && analysis?.clauses.length ? (
                <span className="ml-1.5 text-xs text-slate-400">
                  {analysis.clauses.length}
                </span>
              ) : null}
            </button>
          ))}
        </nav>
      </div>

      {notice && (
        <div className="mb-4 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-800">
          {notice}
        </div>
      )}

      {tab === "overview" && contract && (
        <div className="grid gap-6 lg:grid-cols-3">
          <section className="card lg:col-span-2">
            <div className="card-head">
              <h2 className="card-title">Contract Details</h2>
            </div>
            <div className="card-body grid grid-cols-2 gap-x-6 gap-y-4 text-sm">
              <InfoRow label="Contract ID" value={contract.id} mono />
              <InfoRow label="Type" value={titleCase(contract.contract_type)} />
              <InfoRow label="Counterparty" value={contract.counterparty ?? "--"} />
              <InfoRow label="Department" value={contract.department ?? "--"} />
              <InfoRow
                label="Contract Value"
                value={formatMoney(contract.value_amount, contract.value_currency)}
              />
              <InfoRow label="Currency" value={contract.value_currency ?? "--"} />
              <InfoRow
                label="Effective Date"
                value={contract.effective_date ? formatDate(contract.effective_date) : "--"}
              />
              <InfoRow
                label="Expiration Date"
                value={contract.expiration_date ? formatDate(contract.expiration_date) : "--"}
              />
              <InfoRow label="Auto Renew" value={contract.auto_renew ? "Yes" : "No"} />
              <InfoRow
                label="Renewal Notice"
                value={`${contract.renewal_notice_days ?? 60} days`}
              />
              <InfoRow label="Owner" value={contract.owner_name ?? "--"} />
              <InfoRow label="Owner Email" value={contract.owner_email ?? "--"} />
              <InfoRow
                label="Created"
                value={contract.created_at ? formatDateTime(contract.created_at) : "--"}
              />
              <InfoRow
                label="Last Updated"
                value={contract.updated_at ? formatDateTime(contract.updated_at) : "--"}
              />
            </div>
            {(contract.description || (contract.tags && contract.tags.length > 0)) && (
              <div className="card-body border-t border-slate-100 text-sm">
                {contract.description && (
                  <div className="mb-3">
                    <div className="text-xs text-slate-500 mb-1">Summary</div>
                    <p className="text-slate-700 whitespace-pre-line">
                      {contract.description}
                    </p>
                  </div>
                )}
                {contract.tags && contract.tags.length > 0 && (
                  <div className="flex flex-wrap gap-1.5">
                    {contract.tags.map((tag) => (
                      <span
                        key={tag}
                        className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs text-slate-600"
                      >
                        {tag.replace(/_/g, " ")}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            )}
          </section>

          <section className="card">
            <div className="card-head">
              <h2 className="card-title">Where It Stands</h2>
            </div>
            <div className="card-body">
              <div className="text-lg font-semibold text-slate-900">
                {tracking?.current_stage ?? contract.current_approval_step ?? "Awaiting review"}
              </div>
              <div className="text-sm text-slate-500 mt-1">
                {tracking?.current_department
                  ? `${tracking.current_department} department`
                  : statusLabel(contract.status)}
              </div>

              <div className="mt-4 h-3 w-full overflow-hidden rounded-full bg-slate-200">
                <div
                  className="h-full rounded-full bg-brand-600 transition-all"
                  style={{
                    width: `${Math.min(100, Math.max(0, tracking?.progress.percent ?? 0))}%`,
                  }}
                />
              </div>
              <div className="text-sm text-slate-600 mt-2">
                {tracking
                  ? `${tracking.progress.completed} of ${tracking.progress.total} stages complete`
                  : "Progress unavailable"}
              </div>

              <div className="mt-5 space-y-3 text-sm">
                <ProgressLine
                  icon={Clock}
                  label="Stage waiting"
                  value={
                    contract.estimate?.current_stage_waiting_hours != null
                      ? `${contract.estimate.current_stage_waiting_hours} hours`
                      : "--"
                  }
                />
                <ProgressLine
                  icon={Clock}
                  label="Remaining estimate"
                  value={
                    contract.estimate?.remaining_business_days_estimate != null
                      ? `${contract.estimate.remaining_business_days_estimate} business days`
                      : "Unavailable"
                  }
                />
                <ProgressLine
                  icon={CheckCircle2}
                  label="Estimated completion"
                  value={
                    contract.estimate?.estimated_completion_at
                      ? formatDate(contract.estimate.estimated_completion_at)
                      : "Unavailable"
                  }
                />
                {tracking?.current_reviewer && (
                  <ProgressLine
                    icon={ShieldCheck}
                    label="Reviewer"
                    value={tracking.current_reviewer}
                  />
                )}
              </div>

              {contract.estimate?.estimate_note && (
                <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs text-slate-600">
                  {contract.estimate.estimate_note}
                </div>
              )}
            </div>
          </section>
        </div>
      )}

      {tab === "tracking" && (
        <section className="card">
          <div className="card-head flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="card-title">Contract Lifecycle</h2>
              <p className="text-sm text-slate-500 mt-1">
                Every stage below comes from recorded workflow events, not an estimate.
              </p>
            </div>
            {tracking && (
              <span className="text-sm text-slate-600">
                {tracking.progress.percent}% complete
              </span>
            )}
          </div>
          <div className="card-body">
            {!tracking || tracking.milestones.length === 0 ? (
              <EmptyState
                icon={Layers}
                title="No lifecycle stages recorded yet"
                body="Stages appear as the contract is processed and reviewed."
              />
            ) : (
              <ol className="relative space-y-1">
                {tracking.milestones.map((m, index) => (
                  <li key={`${m.key}-${index}`} className="flex gap-4 pb-4 last:pb-0">
                    <div className="flex flex-col items-center">
                      <MilestoneIcon status={m.status} />
                      {index < tracking.milestones.length - 1 && (
                        <span className="mt-1 w-px flex-1 bg-slate-200" />
                      )}
                    </div>
                    <div className="flex-1 min-w-0 pb-2">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span
                          className={`font-medium ${
                            m.status === "active"
                              ? "text-brand-700"
                              : m.status === "upcoming"
                              ? "text-slate-500"
                              : "text-slate-900"
                          }`}
                        >
                          {m.label}
                        </span>
                        <span className="text-xs text-slate-400">
                          {m.occurred_at ? formatDateTime(m.occurred_at) : "—"}
                        </span>
                      </div>
                      <div className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-500">
                        {m.department && <span>{m.department}</span>}
                        {m.actor_name && (
                          <span>
                            {m.actor_name}
                            {m.actor_role ? ` · ${titleCase(m.actor_role)}` : ""}
                          </span>
                        )}
                        <span className="capitalize">{m.status.replace(/_/g, " ")}</span>
                      </div>
                      {m.description && (
                        <p className="mt-1 text-sm text-slate-600">{m.description}</p>
                      )}
                      {m.comments && (
                        <p className="mt-1 rounded-md bg-slate-50 px-3 py-2 text-sm text-slate-700">
                          “{m.comments}”
                        </p>
                      )}
                    </div>
                  </li>
                ))}
              </ol>
            )}
          </div>
        </section>
      )}

      {tab === "ai" && (
        <div className="grid gap-6 lg:grid-cols-3">
          <section className="card">
            <div className="card-head">
              <h2 className="card-title">AI Risk Assessment</h2>
            </div>
            <div className="card-body">
              <div className="flex items-end gap-3">
                <div className="text-4xl font-bold text-slate-900">
                  {(analysis?.risk_score ?? contract?.risk_score ?? 0).toFixed(1)}
                </div>
                <RiskBadge
                  level={(analysis?.risk_level ?? contract?.risk_level ?? "low").toLowerCase()}
                />
              </div>
              <div className="mt-4 space-y-2 text-sm text-slate-600">
                <div>
                  <span className="text-slate-500">Analysis status: </span>
                  {titleCase(analysis?.analysis_status ?? contract?.analysis_status ?? "pending")}
                </div>
                <div>
                  <span className="text-slate-500">Version analysed: </span>
                  {analysis?.version_number ?? "—"}
                </div>
                <div>
                  <span className="text-slate-500">Clauses extracted: </span>
                  {analysis?.clauses.length ?? 0}
                </div>
                <div>
                  <span className="text-slate-500">Risk findings: </span>
                  {analysis?.risks.length ?? 0}
                </div>
              </div>
              {analysis?.summary && (
                <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm text-slate-700">
                  {analysis.summary}
                </div>
              )}
              {analysis?.processing_error && (
                <div className="mt-4 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-700">
                  {analysis.processing_error}
                </div>
              )}
            </div>
          </section>

          <section className="card lg:col-span-2">
            <div className="card-head">
              <h2 className="card-title">Risk Findings</h2>
            </div>
            <div className="card-body">
              {!analysis || analysis.risks.length === 0 ? (
                <EmptyState
                  icon={Sparkles}
                  title="No AI risk findings"
                  body="Findings appear once the document has been analysed."
                />
              ) : (
                <div className="space-y-3">
                  {analysis.risks.map((risk) => (
                    <div
                      key={risk.id}
                      className="rounded-lg border border-slate-200 p-4"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <SeverityDot severity={risk.severity} />
                          <span className="font-medium text-slate-900">{risk.title}</span>
                        </div>
                        <span className="text-xs font-mono text-slate-500">
                          score {risk.score_total.toFixed(2)}
                        </span>
                      </div>
                      <p className="mt-2 text-sm text-slate-600">{risk.description}</p>
                      {risk.evidence && (
                        <p className="mt-2 border-l-2 border-slate-200 pl-3 text-xs text-slate-500">
                          {risk.evidence}
                        </p>
                      )}
                      {risk.recommendation && (
                        <p className="mt-2 text-sm text-slate-700">
                          <span className="text-slate-500">Recommendation: </span>
                          {risk.recommendation}
                        </p>
                      )}
                      <div className="mt-2 flex flex-wrap gap-3 text-xs text-slate-400">
                        <span>Rule {risk.score_rule.toFixed(2)}</span>
                        <span>NLP {risk.score_nlp.toFixed(2)}</span>
                        <span>LLM {risk.score_llm.toFixed(2)}</span>
                        {risk.source_page != null && <span>Page {risk.source_page}</span>}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </section>
        </div>
      )}

      {tab === "clauses" && (
        <section className="card">
          <div className="card-head">
            <h2 className="card-title">Extracted Clauses</h2>
          </div>
          <div className="card-body">
            {!analysis || analysis.clauses.length === 0 ? (
              <EmptyState
                icon={FileText}
                title="No clauses extracted"
                body="Clauses appear after the contract document has been analysed."
              />
            ) : (
              <div className="space-y-2">
                {analysis.clauses.map((clause) => (
                  <details
                    key={clause.id}
                    className="rounded-lg border border-slate-200 px-4 py-3"
                  >
                    <summary className="cursor-pointer list-none">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-medium text-slate-900">
                          {clause.clause_number ? `${clause.clause_number}. ` : ""}
                          {clause.heading || titleCase(clause.category ?? "Clause")}
                        </span>
                        <span className="flex items-center gap-3 text-xs text-slate-500">
                          {clause.category && (
                            <span className="rounded-full bg-slate-100 px-2 py-0.5">
                              {clause.category.replace(/_/g, " ")}
                            </span>
                          )}
                          {clause.page_number != null && <span>Page {clause.page_number}</span>}
                          <RiskBadge level={(clause.risk_level ?? "low").toLowerCase()} />
                        </span>
                      </div>
                    </summary>
                    <p className="mt-3 whitespace-pre-line text-sm text-slate-700">
                      {clause.body}
                    </p>
                  </details>
                ))}
              </div>
            )}
          </div>
        </section>
      )}

      {tab === "versions" && (
        <section className="card">
          <div className="card-head">
            <h2 className="card-title">Version History</h2>
          </div>
          <div className="card-body">
            {versions.length === 0 ? (
              <EmptyState
                icon={Layers}
                title="No versions yet"
                body="The uploaded document will appear here."
              />
            ) : (
              <div className="table-wrap">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-slate-200 text-left text-slate-500">
                      <th className="pb-3 pr-4 font-medium">Version</th>
                      <th className="pb-3 pr-4 font-medium">Document</th>
                      <th className="pb-3 pr-4 font-medium">Uploaded</th>
                      <th className="pb-3 pr-4 font-medium">Change Summary</th>
                      <th className="pb-3 font-medium"></th>
                    </tr>
                  </thead>
                  <tbody>
                    {versions.map((version) => (
                      <tr key={version.id} className="border-t border-slate-100 align-top">
                        <td className="py-3 pr-4">
                          <div className="font-medium text-slate-900">
                            v{version.version_number}
                          </div>
                          <div className="text-xs text-slate-500">
                            {version.version_label || "—"}
                          </div>
                        </td>
                        <td className="py-3 pr-4">
                          <div className="text-slate-900 break-all">
                            {version.original_filename ?? "—"}
                          </div>
                          <div className="text-xs text-slate-500">
                            {formatBytes(version.size_bytes)}
                            {version.page_count ? ` · ${version.page_count} pages` : ""}
                          </div>
                        </td>
                        <td className="py-3 pr-4 text-slate-600">
                          {version.created_at ? formatDateTime(version.created_at) : "—"}
                        </td>
                        <td className="py-3 pr-4 text-slate-600 max-w-xs">
                          {version.change_summary ?? "—"}
                        </td>
                        <td className="py-3 text-right">
                          <button
                            onClick={() => openDocument(version.id)}
                            disabled={downloading === version.id}
                            className="inline-flex items-center gap-1 text-brand-600 hover:text-brand-700 text-sm font-medium disabled:opacity-50"
                          >
                            <Download className="h-4 w-4" />
                            {downloading === version.id ? "Opening…" : "Open"}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </section>
      )}

      {tab === "response" && (
        <section className="card">
          <div className="card-head">
            <h2 className="card-title flex items-center gap-2">
              <MessageSquare className="h-4 w-4 text-brand-600" /> Send a response to the contract team
            </h2>
          </div>
          <div className="card-body space-y-3">
            <p className="text-sm text-slate-600">
              Use this form to ask a question, confirm details or raise a concern about this contract.
              Your note is recorded in the contract history and the contract team is notified. It does not
              approve, sign or change the contract.
            </p>
            {responseMessage && (
              <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800" role="status">
                {responseMessage}
              </div>
            )}
            {responseError && (
              <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700" role="alert">
                {responseError}
              </div>
            )}
            <div>
              <label className="label" htmlFor="customer-response-note">Your response</label>
              <textarea
                id="customer-response-note"
                rows={5}
                maxLength={4000}
                className="input w-full"
                placeholder="Example: Please confirm the renewal notice period in section 4."
                value={responseNote}
                onChange={(e) => setResponseNote(e.target.value)}
                disabled={responseSending}
              />
              <div className="text-xs text-slate-500 mt-1">{responseNote.length} / 4000 characters</div>
            </div>
            <button
              className="btn btn-primary inline-flex items-center gap-2"
              onClick={sendResponse}
              disabled={responseSending}
            >
              <Send className="h-4 w-4" /> {responseSending ? "Sending..." : "Send response"}
            </button>
          </div>
        </section>
      )}

      {tab === "document" && (
        <section className="card">
          <div className="card-head">
            <h2 className="card-title">Contract Document</h2>
          </div>
          <div className="card-body">
            {latest ? (
              <div className="flex flex-wrap items-center justify-between gap-4">
                <div className="flex items-center gap-3">
                  <div className="inline-flex h-11 w-11 items-center justify-center rounded-lg bg-brand-50 text-brand-700">
                    <FileText className="h-6 w-6" />
                  </div>
                  <div>
                    <div className="font-medium text-slate-900 break-all">
                      {latest.original_filename ?? "Contract document"}
                    </div>
                    <div className="text-xs text-slate-500">
                      v{latest.version_number} · {formatBytes(latest.size_bytes)}
                      {latest.page_count ? ` · ${latest.page_count} pages` : ""}
                    </div>
                  </div>
                </div>
                <button
                  onClick={() => openDocument(latest.id)}
                  disabled={downloading === latest.id}
                  className="btn btn-primary inline-flex items-center gap-2 disabled:opacity-50"
                >
                  <Download className="h-4 w-4" />
                  {downloading === latest.id ? "Opening…" : "Open document"}
                </button>
              </div>
            ) : (
              <EmptyState
                icon={FileText}
                title="No document uploaded"
                body="The contract file has not been attached yet."
              />
            )}
            <p className="mt-4 text-xs text-slate-500">
              Downloads are served by the backend after verifying the stored file hash
              and logging the access.
            </p>
          </div>
        </section>
      )}

      <div className="mt-6 text-center text-sm text-slate-500">
        All values on this page are read from your contract records.
      </div>
    </div>
  );
}

function InfoRow({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div>
      <div className="text-slate-500 text-xs">{label}</div>
      <div className={`font-medium text-slate-900 ${mono ? "font-mono text-xs break-all" : ""}`}>
        {value}
      </div>
    </div>
  );
}

function ProgressLine({
  icon: Icon,
  label,
  value,
}: {
  icon: React.ComponentType<{ className?: string }>;
  label: string;
  value: string;
}) {
  return (
    <div className="flex items-center gap-2 text-slate-600">
      <Icon className="h-4 w-4 text-slate-400 shrink-0" />
      <span className="text-xs text-slate-500">{label}:</span>
      <span className="font-medium text-slate-900">{value}</span>
    </div>
  );
}

function MilestoneIcon({ status }: { status: string }) {
  const base = "h-4 w-4";
  if (status === "completed") return <CheckCircle2 className={`${base} text-green-600`} />;
  if (status === "active") return <Clock className={`${base} text-amber-500`} />;
  if (status === "rejected") return <XCircle className={`${base} text-red-500`} />;
  if (status === "changes_requested")
    return <AlertCircle className={`${base} text-orange-500`} />;
  return <Circle className={`${base} text-slate-300`} />;
}

function SeverityDot({ severity }: { severity: string }) {
  const cls =
    severity === "critical"
      ? "bg-red-600"
      : severity === "high"
      ? "bg-red-500"
      : severity === "medium"
      ? "bg-amber-500"
      : "bg-slate-400";
  return <span className={`inline-block h-2 w-2 rounded-full ${cls}`} />;
}

function RiskBadge({ level, score }: { level: string; score?: number }) {
  const cls =
    level === "critical"
      ? "bg-red-100 text-red-800"
      : level === "high"
      ? "bg-orange-100 text-orange-800"
      : level === "medium"
      ? "bg-amber-100 text-amber-800"
      : "bg-green-100 text-green-800";
  return (
    <span className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium ${cls}`}>
      {titleCase(level)} risk{score !== undefined ? ` · ${score.toFixed(1)}` : ""}
    </span>
  );
}

function StatusBadge({ status }: { status: string }) {
  const cls =
    status === "approved" || status === "active"
      ? "bg-green-100 text-green-800"
      : status === "pending_approval" || status === "in_review"
      ? "bg-amber-100 text-amber-800"
      : status === "rejected"
      ? "bg-red-100 text-red-800"
      : status === "changes_requested"
      ? "bg-orange-100 text-orange-800"
      : "bg-slate-100 text-slate-700";
  return (
    <span className={`inline-flex items-center px-3 py-1 rounded-full text-xs font-medium ${cls}`}>
      {statusLabel(status)}
    </span>
  );
}

function EmptyState({
  icon: Icon,
  title,
  body,
}: {
  icon: React.ComponentType<{ className?: string }>;
  title: string;
  body: string;
}) {
  return (
    <div className="text-center py-8">
      <Icon className="h-9 w-9 text-slate-300 mx-auto mb-3" />
      <div className="font-medium text-slate-700">{title}</div>
      <div className="text-sm text-slate-500 mt-1">{body}</div>
    </div>
  );
}

function statusLabel(status: string): string {
  return (
    {
      draft: "Draft",
      analysis_complete: "Ready for Review",
      pending_approval: "Pending Approval",
      approved: "Approved",
      active: "Active",
      rejected: "Rejected",
      changes_requested: "Changes Requested",
      expired: "Expired",
      renewed: "Renewed",
      terminated: "Terminated",
    }[status] ?? titleCase(status)
  );
}

function titleCase(value: string): string {
  return (value || "")
    .replace(/_/g, " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

function formatMoney(amount?: number, currency?: string): string {
  if (amount === undefined || amount === null) return "--";
  const code = currency || "USD";
  try {
    return new Intl.NumberFormat(undefined, {
      style: "currency",
      currency: code,
      maximumFractionDigits: 2,
    }).format(amount);
  } catch {
    return `${amount.toLocaleString()} ${code}`;
  }
}

function formatBytes(bytes?: number | null): string {
  if (bytes === undefined || bytes === null) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
