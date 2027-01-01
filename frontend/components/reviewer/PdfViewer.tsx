"use client";

import { useEffect, useState } from "react";
import { AlertTriangle, ChevronLeft, ChevronRight, Download, FileText, Loader2, ZoomIn } from "lucide-react";
import { api, getErrorMessage } from "@/lib/api";

/**
 * Authenticated document viewer.
 *
 * The download endpoint requires a bearer token, so the file is fetched with
 * axios as a blob and displayed from an object URL instead of pointing an
 * <iframe> at a protected URL. Only PDFs are rendered in place; other formats
 * offer a secure download.
 */
export default function PdfViewer({
  contractId,
  versionId,
  filename,
  pageCount,
}: {
  contractId: string;
  versionId?: string | null;
  filename?: string | null;
  pageCount?: number | null;
}) {
  const [url, setUrl] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [zoom, setZoom] = useState(100);

  const isPdf = (filename || "").toLowerCase().endsWith(".pdf");
  const totalPages = pageCount && pageCount > 0 ? pageCount : null;

  useEffect(() => {
    if (!versionId) {
      setUrl(null);
      return;
    }
    let active = true;
    let objectUrl: string | null = null;
    setLoading(true);
    setError(null);
    setPage(1);
    api
      .get(`/contracts/${contractId}/versions/${versionId}/download`, {
        responseType: "blob",
      })
      .then((response) => {
        objectUrl = URL.createObjectURL(
          new Blob([response.data], { type: response.headers["content-type"] || "application/pdf" })
        );
        if (active) setUrl(objectUrl);
      })
      .catch((err) => {
        if (active) setError(getErrorMessage(err, "Could not load the contract document."));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [contractId, versionId]);

  return (
    <div className="card overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-slate-50 px-3 py-2">
        <div className="flex min-w-0 items-center gap-2 text-xs font-medium text-slate-700">
          <FileText className="h-4 w-4 shrink-0 text-slate-500" />
          <span className="truncate">{filename || "Contract document"}</span>
        </div>
        <div className="flex items-center gap-1.5">
          {/* Page navigation and zoom apply to the embedded PDF viewer. */}
          <button
            type="button"
            className="btn btn-ghost px-2 py-1"
            onClick={() => setPage((current) => Math.max(1, current - 1))}
            disabled={!isPdf || page <= 1}
            aria-label="Previous page"
          >
            <ChevronLeft className="h-4 w-4" />
          </button>
          <span className="min-w-[70px] text-center text-[11px] text-slate-600">
            Page {page}
            {totalPages ? ` / ${totalPages}` : ""}
          </span>
          <button
            type="button"
            className="btn btn-ghost px-2 py-1"
            onClick={() =>
              setPage((current) => (totalPages ? Math.min(totalPages, current + 1) : current + 1))
            }
            disabled={!isPdf || (totalPages != null && page >= totalPages)}
            aria-label="Next page"
          >
            <ChevronRight className="h-4 w-4" />
          </button>
          <span className="mx-1 h-4 w-px bg-slate-200" />
          <ZoomIn className="h-3.5 w-3.5 text-slate-400" />
          <select
            className="rounded border border-slate-200 bg-white px-1.5 py-1 text-[11px] text-slate-700"
            value={zoom}
            onChange={(event) => setZoom(Number(event.target.value))}
            disabled={!isPdf}
            aria-label="Zoom"
          >
            {[75, 100, 125, 150, 200].map((value) => (
              <option key={value} value={value}>
                {value}%
              </option>
            ))}
          </select>
          {url && (
            <a
              href={url}
              download={filename || "contract.pdf"}
              className="btn btn-ghost px-2 py-1"
              aria-label="Download document"
            >
              <Download className="h-4 w-4" />
            </a>
          )}
        </div>
      </div>

      <div className="relative h-[70vh] min-h-[420px] bg-slate-100">
        {!versionId && (
          <div className="flex h-full flex-col items-center justify-center text-sm text-slate-500">
            <FileText className="h-10 w-10 text-slate-300" />
            <p className="mt-2">No document version is attached to this contract.</p>
          </div>
        )}

        {loading && (
          <div className="flex h-full items-center justify-center text-sm text-slate-500">
            <Loader2 className="mr-2 h-4 w-4 animate-spin" /> Loading document…
          </div>
        )}

        {!loading && error && (
          <div className="flex h-full flex-col items-center justify-center px-6 text-center text-sm text-rose-600">
            <AlertTriangle className="h-8 w-8" />
            <p className="mt-2">{error}</p>
          </div>
        )}

        {!loading && !error && url && isPdf && (
          <iframe
            key={`${url}-${page}-${zoom}`}
            src={`${url}#page=${page}&zoom=${zoom}`}
            title="Contract document"
            className="h-full w-full border-0"
          />
        )}

        {!loading && !error && url && !isPdf && (
          <div className="flex h-full flex-col items-center justify-center gap-3 px-6 text-center text-sm text-slate-600">
            <FileText className="h-10 w-10 text-slate-300" />
            <p>In-browser preview is available for PDF documents only.</p>
            <a href={url} download={filename || "contract"} className="btn btn-secondary text-xs">
              <Download className="h-3.5 w-3.5" /> Download to review
            </a>
          </div>
        )}
      </div>
    </div>
  );
}
