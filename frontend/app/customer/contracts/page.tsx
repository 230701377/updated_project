"use client";

import { useEffect, useState, useCallback } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import {
  fetchCustomerContracts,
  type CustomerContract,
} from "@/lib/customer";
import { useAuth } from "@/lib/api";
import { formatDate } from "@/lib/utils";
import { Search, Filter, FileText, ArrowRight, RefreshCw } from "lucide-react";

const STATUS_OPTIONS = [
  { value: "", label: "All statuses" },
  { value: "pending_approval", label: "Pending approval" },
  { value: "in_review", label: "In review" },
  { value: "approved", label: "Approved" },
  { value: "active", label: "Active" },
  { value: "rejected", label: "Rejected" },
  { value: "changes_requested", label: "Changes requested" },
];

export default function CustomerContractsPage() {
  const router = useRouter();
  const { user } = useAuth();

  const [items, setItems] = useState<CustomerContract[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize] = useState(25);
  const [pages, setPages] = useState(1);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("");

  const load = useCallback(
    async (params: { q?: string; status?: string; page: number; page_size: number }) => {
      try {
        setLoading(true);
        setError(null);
        const data = await fetchCustomerContracts(params);
        if (params.page === page) {
          setItems(data.items);
          setTotal(data.total);
          setPages(data.pages);
        }
      } catch (err: any) {
        setError(getErrorMessage(err, "Unable to load contracts"));
      } finally {
        setLoading(false);
      }
    },
    [page]
  );

  useEffect(() => {
    load({ q: search || undefined, status: status || undefined, page, page_size: pageSize });
  }, [load, page]);

  const refresh = async () => {
    setRefreshing(true);
    await load({ q: search || undefined, status: status || undefined, page, page_size: pageSize });
    setRefreshing(false);
  };

  const gotoPage = (next: number) => {
    if (next < 1 || next > pages) return;
    setPage(next);
  };

  return (
    <div className="px-6 py-8">
      <div className="mb-6 flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">My Contracts</h1>
          <p className="text-slate-500 mt-1">
            Contracts assigned to {user?.full_name ?? "you"}.
          </p>
        </div>
        <button
          onClick={refresh}
          className="inline-flex items-center gap-2 px-3 py-2 rounded-md text-sm text-slate-600 hover:bg-slate-100 disabled:opacity-50"
          disabled={refreshing}
        >
          <RefreshCw className={`h-4 w-4 ${refreshing ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      <div className="card mb-6">
        <div className="card-body flex flex-wrap items-center gap-3">
          <div className="relative flex-1 min-w-[200px] max-w-xs">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
            <input
              type="search"
              placeholder="Search by name, counterparty, or contract number"
              className="input !pl-9"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
          <div className="relative">
            <Filter className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
            <select
              className="input !pl-9 appearance-none"
              value={status}
              onChange={(e) => setStatus(e.target.value)}
            >
              {STATUS_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </div>
        </div>
      </div>

      {error && !items.length && (
        <div className="card mb-6">
          <div className="card-body text-center">
            <div className="text-slate-500 mb-3">{error}</div>
            <button onClick={refresh} className="btn btn-primary">
              Retry
            </button>
          </div>
        </div>
      )}

      {items.length === 0 && !loading && !error && (
        <div className="card">
          <div className="card-body text-center py-10">
            <FileText className="h-10 w-10 text-slate-300 mx-auto mb-3" />
            <div className="text-slate-500">No contracts match your filters.</div>
          </div>
        </div>
      )}

      {items.length > 0 && (
        <div className="card">
          <div className="table-wrap">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-slate-200 text-left text-slate-500">
                  <th className="pb-3 pr-4 font-medium">Contract</th>
                  <th className="pb-3 pr-4 font-medium">ID</th>
                  <th className="pb-3 pr-4 font-medium">Type</th>
                  <th className="pb-3 pr-4 font-medium">Submitted</th>
                  <th className="pb-3 pr-4 font-medium">Current Department</th>
                  <th className="pb-3 pr-4 font-medium">Status</th>
                  <th className="pb-3 pr-4 font-medium">Progress</th>
                  <th className="pb-3 font-medium"></th>
                </tr>
              </thead>
              <tbody>
                {items.map((c) => (
                  <tr key={c.id} className="border-t border-slate-100">
                    <td className="py-3 pr-4 font-medium text-slate-900">
                      <div className="flex items-center gap-2">
                        <FileText className="h-4 w-4 text-slate-400 shrink-0" />
                        <span>{c.title}</span>
                      </div>
                    </td>
                    <td className="py-3 pr-4 text-slate-500 font-mono text-xs">
                      {c.contract_number}
                    </td>
                    <td className="py-3 pr-4 text-slate-500">{c.contract_type}</td>
                    <td className="py-3 pr-4 text-slate-500">
                      {formatDate(c.created_at)}
                    </td>
                    <td className="py-3 pr-4 text-slate-600">
                      {c.current_approval_step ?? "Awaiting review"}
                    </td>
                    <td className="py-3 pr-4">
                      <StatusBadge status={c.status} />
                    </td>
                    <td className="py-3 pr-4">
                      <ProgressBar value={(c.processing_progress ?? 100) as number} />
                    </td>
                    <td className="py-3">
                      <Link
                        href={`/customer/contracts/${c.id}`}
                        className="inline-flex items-center gap-1 text-brand-600 hover:text-brand-700 text-sm font-medium"
                      >
                        View details
                        <ArrowRight className="h-4 w-4" />
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {pages > 1 && (
            <div className="card-body border-t border-slate-100 pt-4 flex items-center justify-between">
              <div className="text-sm text-slate-500">
                Showing page {page} of {pages} — {total} contract{total !== 1 ? "s" : ""}
              </div>
              <div className="flex items-center gap-2">
                <button
                  className="btn btn-ghost"
                  onClick={() => gotoPage(page - 1)}
                  disabled={page <= 1}
                >
                  Previous
                </button>
                <button
                  className="btn btn-ghost"
                  onClick={() => gotoPage(page + 1)}
                  disabled={page >= pages}
                >
                  Next
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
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
    <span className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium ${cls}`}>
      {statusLabel(status)}
    </span>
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
    } [status] ?? status.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase())
  );
}

function ProgressBar({ value }: { value: number }) {
  return (
    <div className="inline-flex items-center gap-2">
      <div className="h-2 w-20 overflow-hidden rounded-full bg-slate-200">
        <div
          className="h-full rounded-full bg-brand-600"
          style={{ width: `${Math.min(100, Math.max(0, value))}%` }}
        />
      </div>
      <span className="text-xs text-slate-500 font-mono">
        {Math.round(Math.min(100, Math.max(0, value)))}%
      </span>
    </div>
  );
}

function getErrorMessage(err: any, fallback = "An unexpected error occurred"): string {
  if (!err) return fallback;
  if (typeof err === "string") return err;
  const data = err?.response?.data;
  if (data) {
    if (typeof data === "string") return data;
    if (typeof data?.detail === "string") return data.detail;
    if (data?.detail && typeof data.detail === "object") {
      if (typeof data.detail.message === "string") return data.detail.message;
      if (typeof data.detail.error === "string") return data.detail.error;
    }
    if (typeof data?.message === "string") return data.message;
    if (typeof data?.error === "string") return data.error;
  }
  if (typeof err?.message === "string") return err.message;
  try {
    return JSON.stringify(err);
  } catch {
    return fallback;
  }
}
