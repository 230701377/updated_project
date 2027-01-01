"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { useAuth } from "@/lib/api";
import { formatDateTime } from "@/lib/utils";
import {
  History,
  FileText,
  Clock,
  CheckCircle,
  XCircle,
  AlertCircle,
  ArrowRight,
} from "lucide-react";

interface ContractEvent {
  id: string;
  contract_id: string;
  contract_number: string;
  contract_title: string;
  action: string;
  description: string;
  status: string;
  performed_by: string;
  performed_at: string;
  link: string;
}

export default function CustomerHistoryPage() {
  const router = useRouter();
  const { user } = useAuth();
  const [events, setEvents] = useState<ContractEvent[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function load() {
      try {
        setLoading(true);
        setError(null);
        const res = await fetch("/api/proxy/my/activity");
        if (!res.ok) {
          throw new Error("Unable to load contract history");
        }
        const data = await res.json();
        if (!cancelled) {
          setEvents(data.events || []);
        }
      } catch (err: any) {
        if (!cancelled) setError(err.message || "Unable to load contract history");
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    load();
    return () => { cancelled = true; };
  }, []);

  const getEventIcon = (action: string) => {
    switch (action) {
      case "contract.create":
      case "contract.upload_document":
        return FileText;
      case "contract.submit_for_approval":
        return AlertCircle;
      case "approval.approved":
        return CheckCircle;
      case "approval.rejected":
      case "approval.changes_requested":
        return XCircle;
      default:
        return Clock;
    }
  };

  const getEventColor = (action: string) => {
    switch (action) {
      case "contract.create":
      case "contract.upload_document":
        return "text-blue-600 bg-blue-100";
      case "contract.submit_for_approval":
        return "text-amber-600 bg-amber-100";
      case "approval.approved":
        return "text-green-600 bg-green-100";
      case "approval.rejected":
        return "text-red-600 bg-red-100";
      case "approval.changes_requested":
        return "text-orange-600 bg-orange-100";
      default:
        return "text-slate-600 bg-slate-100";
    }
  };

  const formatActionLabel = (action: string): string => {
    const labels: Record<string, string> = {
      "contract.create": "Contract Created",
      "contract.upload_document": "Document Uploaded",
      "contract.submit_for_approval": "Submitted for Approval",
      "approval.approved": "Approved",
      "approval.rejected": "Rejected",
      "approval.changes_requested": "Changes Requested",
      "contract.activate": "Contract Activated",
      "contract.renew": "Contract Renewed",
      "contract.archive": "Contract Archived",
    };
    return labels[action] || action.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
  };

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center text-slate-500">
        <div className="animate-spin rounded-full h-8 w-8 border-2 border-brand-600 border-t-transparent" />
      </div>
    );
  }

  if (error && !events.length) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <div className="text-center">
          <div className="text-slate-500 mb-2">{error}</div>
          <button
            onClick={() => window.location.reload()}
            className="btn btn-primary mt-4"
          >
            Retry
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="px-6 py-8">
      <div className="mb-6">
        <h1 className="text-2xl font-bold text-slate-900">Contract History</h1>
        <p className="text-slate-500 mt-1">
          Your contract activity timeline across all contracts.
        </p>
      </div>

      {events.length === 0 && !loading && (
        <div className="card">
          <div className="card-body text-center py-10">
            <History className="h-10 w-10 text-slate-300 mx-auto mb-3" />
            <div className="text-slate-500">No contract activity yet.</div>
          </div>
        </div>
      )}

      {events.length > 0 && (
        <div className="card">
          <div className="divide-y divide-slate-100">
            {events.map((event) => {
              const Icon = getEventIcon(event.action);
              const colorClass = getEventColor(event.action);

              return (
                <div
                  key={event.id}
                  className="flex gap-4 p-4 hover:bg-slate-50 transition-colors"
                >
                  <div className={`mt-1 ${colorClass} rounded-full flex items-center justify-center h-10 w-10 shrink-0`}>
                    <Icon className="h-5 w-5" />
                  </div>
                  <div className="flex-1 min-w-0">
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="font-medium text-slate-900">
                            {formatActionLabel(event.action)}
                          </span>
                          <span className="text-slate-300">·</span>
                          <Link
                            href={`/customer/contracts/${event.contract_id}`}
                            className="text-brand-600 hover:text-brand-700 text-sm font-medium truncate"
                          >
                            {event.contract_title}
                          </Link>
                        </div>
                        <div className="text-sm text-slate-500 mt-1">
                          {event.description}
                        </div>
                      </div>
                      <div className="text-right shrink-0">
                        <div className="text-xs text-slate-400">
                          {formatDateTime(event.performed_at)}
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>

          {events.length > 0 && (
            <div className="card-body border-t border-slate-100 pt-4 text-center text-sm text-slate-500">
              Showing {events.length} event{events.length !== 1 ? "s" : ""} from your contract history.
            </div>
          )}
        </div>
      )}

      <div className="mt-6 text-center text-sm text-slate-500">
        Contract history reflects all activities performed on your contracts.
      </div>
    </div>
  );
}
