"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { ArrowLeft, FileText, Eye, Save, Info, FileSearch } from "lucide-react";
import { api, getErrorMessage, useAuth } from "@/lib/api";
import { hasCapability } from "@/lib/roles";
import FilenameClueCard, { type FilenameClueResult } from "@/components/FilenameClueCard";

/** Mirrors ALLOWED_UPLOAD_EXTENSIONS in backend/app/services/parser.py */
const ACCEPTED_UPLOAD_TYPES =
  ".pdf,.docx,.doc,.txt,.md,.markdown,.rtf,.html,.htm,.csv,.xml,.json,.png,.jpg,.jpeg,.tif,.tiff,.bmp";

type FieldSpec = {
  key: string;
  label: string;
  type: "text" | "textarea" | "date" | "number" | "select";
  required?: boolean;
  integer?: boolean;
  min?: number;
  max?: number;
  default?: string | number;
  options?: string[];
  max_length?: number;
};

type DraftTemplate = {
  template_key: string;
  name: string;
  document_title: string;
  contract_type: string;
  description: string;
  required_clauses: string[];
  recommended_clauses: string[];
  fields: FieldSpec[];
  clauses: { clause_number: string; heading: string }[];
  clause_count: number;
};

type TemplatesResponse = {
  templates: DraftTemplate[];
  selected_template_key: string | null;
  contract_types: string[];
  company_roles: string[];
  default_company_role: string;
};

const TYPE_LABELS: Record<string, string> = {
  nda: "NDA (Non-Disclosure Agreement)",
  msa: "MSA (Master Services Agreement)",
  sow: "SOW (Statement of Work)",
  vendor: "Vendor Agreement",
  service: "Service Agreement",
};

const ROLE_LABELS: Record<string, string> = {
  supplier: "Supplier",
  service_provider: "Service Provider",
  customer: "Customer",
  purchaser: "Purchaser",
};

function initialFields(template: DraftTemplate | undefined): Record<string, string> {
  const out: Record<string, string> = {};
  (template?.fields ?? []).forEach((f) => {
    out[f.key] = f.default !== undefined && f.default !== null ? String(f.default) : "";
  });
  return out;
}

/**
 * Structured contract creation from company templates.
 * Deterministic: the template is chosen by contract type + our company role.
 * No AI is used on this page. The existing upload dialog stays available.
 */
export default function NewContractFromTemplatePage() {
  const router = useRouter();
  const qc = useQueryClient();
  const { user } = useAuth();
  const canCreate = hasCapability(user?.role, "contract:create");

  const { data: profile } = useQuery({
    queryKey: ["company-profile"],
    queryFn: async () => (await api.get("/company/profile")).data,
  });

  const [contractType, setContractType] = useState("nda");
  const [companyRole, setCompanyRole] = useState("");
  const [roleTouched, setRoleTouched] = useState(false);
  const [templateKey, setTemplateKey] = useState("");
  const [fields, setFields] = useState<Record<string, string>>({});
  const [title, setTitle] = useState("");
  const [department, setDepartment] = useState("");

  const [previewText, setPreviewText] = useState("");
  const [renderedText, setRenderedText] = useState("");
  const [previewInfo, setPreviewInfo] = useState<any>(null);

  // Phase 5: optional reference file for a read-only filename clue.
  const [clueFile, setClueFile] = useState<File | null>(null);
  const [clueResult, setClueResult] = useState<FilenameClueResult | null>(null);
  const [clueLoading, setClueLoading] = useState(false);
  const [clueError, setClueError] = useState<string | null>(null);
  const [clueTextPreview, setClueTextPreview] = useState<string | null>(null);

  useEffect(() => {
    if (profile?.default_role && !roleTouched) {
      setCompanyRole(profile.default_role);
    }
  }, [profile, roleTouched]);

  const { data: templatesData, isLoading } = useQuery({
    queryKey: ["draft-templates", contractType, companyRole],
    queryFn: async () =>
      (
        await api.get("/contract-drafts/templates", {
          params: { contract_type: contractType, company_role: companyRole || undefined },
        })
      ).data as TemplatesResponse,
    enabled: !!companyRole,
  });

  const templates = templatesData?.templates ?? [];
  const selectedKey = templateKey || templatesData?.selected_template_key || "";
  const selectedTemplate = useMemo(
    () => templates.find((t) => t.template_key === selectedKey) ?? templates[0],
    [templates, selectedKey]
  );

  useEffect(() => {
    setTemplateKey("");
    setPreviewText("");
    setRenderedText("");
    setPreviewInfo(null);
  }, [contractType, companyRole]);

  useEffect(() => {
    if (selectedTemplate) {
      setFields(initialFields(selectedTemplate));
      setPreviewText("");
      setRenderedText("");
      setPreviewInfo(null);
    }
    // Only reset the form when the chosen template key changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedTemplate?.template_key]);

  const setField = (key: string, value: string) => {
    setFields((prev) => ({ ...prev, [key]: value }));
  };

  const clueCompany = fields.counterparty_name || fields.customer_name || "";

  useEffect(() => {
    let cancelled = false;
    setClueTextPreview(null);
    if (!clueFile) return;
    if (/\.(txt|md|markdown|csv|json|xml|html?)$/i.test(clueFile.name)) {
      clueFile
        .text()
        .then((text) => {
          if (!cancelled) setClueTextPreview(text.slice(0, 1500));
        })
        .catch(() => {});
    }
    return () => {
      cancelled = true;
    };
  }, [clueFile]);

  // The clue is read-only: this effect never calls setContractType or setFields.
  useEffect(() => {
    if (!clueFile) {
      setClueResult(null);
      setClueError(null);
      setClueLoading(false);
      return;
    }
    let cancelled = false;
    setClueLoading(true);
    setClueError(null);
    const timer = setTimeout(() => {
      api
        .post("/contracts/filename-clue", {
          filename: clueFile.name,
          size_bytes: clueFile.size,
          selected_contract_type: contractType,
          selected_company: clueCompany || null,
          text_preview: clueTextPreview || null,
        })
        .then((res) => {
          if (!cancelled) setClueResult(res.data);
        })
        .catch((err) => {
          if (!cancelled) {
            setClueResult(null);
            setClueError(getErrorMessage(err, "Could not read filename clues"));
          }
        })
        .finally(() => {
          if (!cancelled) setClueLoading(false);
        });
    }, 300);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [clueFile, clueTextPreview, contractType, clueCompany]);

  const cleanPayloadFields = () => {
    const out: Record<string, string> = {};
    Object.entries(fields).forEach(([key, value]) => {
      if (value !== "") out[key] = value;
    });
    return out;
  };

  const preview = useMutation({
    mutationFn: async () => {
      const res = await api.post("/contract-drafts/preview", {
        template_key: selectedTemplate?.template_key,
        company_role: companyRole,
        fields: cleanPayloadFields(),
      });
      return res.data;
    },
    onSuccess: (data: any) => {
      setPreviewInfo(data);
      setRenderedText(data.rendered_text);
      setPreviewText(data.rendered_text);
      toast.success("Draft preview generated");
    },
    onError: (e) => toast.error(getErrorMessage(e, "Could not preview the draft")),
  });

  const create = useMutation({
    mutationFn: async () => {
      const edited = previewText !== renderedText ? previewText : undefined;
      const res = await api.post("/contract-drafts", {
        template_key: selectedTemplate?.template_key,
        company_role: companyRole,
        fields: cleanPayloadFields(),
        title: title.trim() || undefined,
        department: department.trim() || undefined,
        document_text: edited,
      });
      return res.data;
    },
    onSuccess: (data: any) => {
      toast.success(
        `Draft created with ${data.clause_count} extracted clause${data.clause_count === 1 ? "" : "s"}`
      );
      qc.invalidateQueries({ queryKey: ["contracts"] });
      router.push(`/contracts/${data.contract.id}`);
    },
    onError: (e) => toast.error(getErrorMessage(e, "Could not create the draft")),
  });

  const edited = previewText !== "" && previewText !== renderedText;

  if (!canCreate) {
    return (
      <div className="p-8 max-w-3xl mx-auto">
        <div className="card p-6">
          <h1 className="text-xl font-semibold text-slate-900">Create from template</h1>
          <p className="text-sm text-slate-600 mt-2">
            Only Admin and Contract User can create contracts. You can still view existing contracts.
          </p>
          <Link href="/contracts" className="btn bg-slate-100 text-slate-700 mt-4 inline-flex">
            <ArrowLeft className="h-4 w-4" /> Back to contracts
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="p-8 max-w-6xl mx-auto space-y-6">
      <div className="flex items-center justify-between gap-3">
        <div>
          <Link href="/contracts" className="text-xs text-slate-500 hover:text-brand-600 inline-flex items-center gap-1">
            <ArrowLeft className="h-3.5 w-3.5" /> Back to contracts
          </Link>
          <h1 className="text-2xl font-semibold text-slate-900 mt-1 flex items-center gap-2">
            <FileText className="h-6 w-6 text-brand-600" /> Create contract from template
          </h1>
          <p className="text-sm text-slate-500 mt-1">
            Choose a type and our role. The template is selected by rule. AI is not used in this step.
          </p>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <div className="lg:col-span-2 space-y-6">
          <div className="card p-5 space-y-4">
            <h2 className="text-sm font-bold text-slate-900">1. Contract type and our role</h2>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <label className="text-xs font-semibold text-slate-700">
                Contract type
                <select
                  className="input text-sm mt-1 w-full"
                  value={contractType}
                  onChange={(e) => setContractType(e.target.value)}
                >
                  {(templatesData?.contract_types ?? ["nda", "msa", "sow", "vendor", "service"]).map((t) => (
                    <option key={t} value={t}>{TYPE_LABELS[t] ?? t}</option>
                  ))}
                </select>
              </label>
              <label className="text-xs font-semibold text-slate-700">
                Our role in this contract
                <select
                  className="input text-sm mt-1 w-full"
                  value={companyRole}
                  onChange={(e) => {
                    setRoleTouched(true);
                    setCompanyRole(e.target.value);
                  }}
                >
                  {(templatesData?.company_roles ?? ["supplier", "service_provider", "customer", "purchaser"]).map((r) => (
                    <option key={r} value={r}>{ROLE_LABELS[r] ?? r}</option>
                  ))}
                </select>
              </label>
            </div>

            {templates.length > 1 && (
              <label className="text-xs font-semibold text-slate-700 block">
                Template
                <select
                  className="input text-sm mt-1 w-full"
                  value={selectedTemplate?.template_key ?? ""}
                  onChange={(e) => setTemplateKey(e.target.value)}
                >
                  {templates.map((t) => (
                    <option key={t.template_key} value={t.template_key}>{t.name}</option>
                  ))}
                </select>
              </label>
            )}

            {selectedTemplate && (
              <div className="rounded-md bg-slate-50 border border-slate-200 p-3 text-xs text-slate-600 space-y-2">
                <div className="font-semibold text-slate-800">{selectedTemplate.document_title}</div>
                <div>{selectedTemplate.description}</div>
                <div className="flex flex-wrap gap-1.5">
                  {selectedTemplate.clauses.map((c) => (
                    <span key={c.clause_number} className="px-1.5 py-0.5 rounded bg-white border border-slate-200">
                      {c.clause_number}. {c.heading}
                    </span>
                  ))}
                </div>
              </div>
            )}

            <div className="pt-2 border-t border-slate-100">
              <label className="text-xs font-semibold text-slate-700 block">
                Reference document for filename clue (optional)
                <input
                  type="file"
                  accept={ACCEPTED_UPLOAD_TYPES}
                  className="input text-sm mt-1 w-full"
                  onChange={(e) => setClueFile(e.target.files?.[0] ?? null)}
                />
              </label>
              <p className="text-[11px] text-slate-500 mt-1 flex items-center gap-1">
                <FileSearch className="h-3.5 w-3.5" /> The file is not saved. The clue only checks the filename
                against your selected type and does not change your choices.
              </p>
              <FilenameClueCard clue={clueResult} loading={clueLoading} error={clueError} />
            </div>
          </div>

          <div className="card p-5 space-y-4">
            <h2 className="text-sm font-bold text-slate-900">2. Fill in the contract details</h2>
            {isLoading && <div className="text-sm text-slate-500">Loading templates…</div>}
            {selectedTemplate && (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                {selectedTemplate.fields.map((spec) => (
                  <label
                    key={spec.key}
                    className={`text-xs font-semibold text-slate-700 ${spec.type === "textarea" ? "md:col-span-2" : ""}`}
                  >
                    {spec.label}
                    {spec.required && <span className="text-rose-500"> *</span>}
                    {spec.type === "textarea" ? (
                      <textarea
                        className="input text-sm mt-1 w-full"
                        rows={4}
                        maxLength={spec.max_length ?? 4000}
                        value={fields[spec.key] ?? ""}
                        onChange={(e) => setField(spec.key, e.target.value)}
                      />
                    ) : spec.type === "select" ? (
                      <select
                        className="input text-sm mt-1 w-full"
                        value={fields[spec.key] ?? ""}
                        onChange={(e) => setField(spec.key, e.target.value)}
                      >
                        {(spec.options ?? []).map((opt) => (
                          <option key={opt} value={opt}>{opt}</option>
                        ))}
                      </select>
                    ) : (
                      <input
                        className="input text-sm mt-1 w-full"
                        type={spec.type === "date" ? "date" : spec.type === "number" ? "number" : "text"}
                        min={spec.min}
                        max={spec.max}
                        step={spec.type === "number" ? (spec.integer ? 1 : "any") : undefined}
                        maxLength={spec.max_length}
                        value={fields[spec.key] ?? ""}
                        onChange={(e) => setField(spec.key, e.target.value)}
                      />
                    )}
                  </label>
                ))}
              </div>
            )}

            <div className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-2 border-t border-slate-100">
              <label className="text-xs font-semibold text-slate-700">
                Contract title (optional)
                <input
                  className="input text-sm mt-1 w-full"
                  placeholder="Auto-filled from template and counterparty"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                />
              </label>
              <label className="text-xs font-semibold text-slate-700">
                Department (optional)
                <input
                  className="input text-sm mt-1 w-full"
                  value={department}
                  onChange={(e) => setDepartment(e.target.value)}
                />
              </label>
            </div>

            <div className="flex items-center gap-2">
              <button
                className="btn bg-white border border-slate-300 text-slate-700 hover:bg-slate-50"
                onClick={() => preview.mutate()}
                disabled={preview.isPending || !selectedTemplate}
              >
                <Eye className="h-4 w-4" />
                {preview.isPending ? "Generating preview…" : "Preview draft"}
              </button>
            </div>
          </div>
        </div>

        <div className="space-y-4">
          <div className="card p-5 space-y-3">
            <h2 className="text-sm font-bold text-slate-900">3. Preview and edit</h2>
            {!previewInfo ? (
              <div className="text-xs text-slate-500 flex gap-2">
                <Info className="h-4 w-4 shrink-0 text-slate-400" />
                Fill the form and click Preview draft. The generated text is deterministic from your fields.
              </div>
            ) : (
              <>
                <div className="text-xs text-slate-600">
                  {previewInfo.template_name} · {previewInfo.clause_count} template clauses
                </div>
                <textarea
                  className="input text-xs w-full font-mono leading-relaxed"
                  rows={26}
                  value={previewText}
                  onChange={(e) => setPreviewText(e.target.value)}
                />
                {edited && (
                  <div className="text-[11px] text-amber-700 bg-amber-50 border border-amber-200 rounded p-2">
                    Your edits will be saved instead of the generated text.
                  </div>
                )}
                <button
                  className="btn btn-primary w-full"
                  onClick={() => create.mutate()}
                  disabled={create.isPending}
                >
                  <Save className="h-4 w-4" />
                  {create.isPending ? "Creating draft…" : "Create draft contract"}
                </button>
              </>
            )}
          </div>
          <div className="card p-4 text-xs text-slate-500">
            After the draft is saved, extracted clauses are shown on the contract page. Upload a new version or
            use AI analysis there when you need it. The existing upload dialog on the Contracts page is unchanged.
          </div>
        </div>
      </div>
    </div>
  );
}
