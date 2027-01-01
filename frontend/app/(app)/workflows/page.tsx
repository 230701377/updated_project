"use client";

import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { api, getErrorMessage, useAuth } from "@/lib/api";
import toast from "react-hot-toast";
import {
  Workflow, Plus, Trash2, ArrowUp, ArrowDown, Save, RotateCw, AlertTriangle, Pencil, X,
} from "lucide-react";
import { CONTRACT_TYPES } from "@/lib/utils";

const APPROVAL_ROLES = [
  { value: "legal", label: "Legal" },
  { value: "manager", label: "Manager" },
  { value: "finance", label: "Finance" },
  { value: "compliance_security", label: "Compliance & Security" },
];
const RISK_LEVELS = ["low", "medium", "high", "critical"];
const CONTRACT_TYPE_OPTIONS = CONTRACT_TYPES.filter((t) => t.value !== "auto_detect");

type StepForm = {
  name: string;
  role: string;
  sla_hours: number;
  cond_min: string;
  cond_max: string;
  cond_risks: string;
};

type WorkflowForm = {
  name: string;
  description: string;
  is_default: boolean;
  match_min: string;
  match_max: string;
  match_risks: string[];
  match_types: string[];
  steps: StepForm[];
};

const emptyStep = (role = "legal"): StepForm => ({
  name: "Review", role, sla_hours: 48, cond_min: "", cond_max: "", cond_risks: "",
});

function toForm(wf: any): WorkflowForm {
  const def = wf?.definition || {};
  const match = def.match || {};
  return {
    name: wf?.name || "",
    description: wf?.description || "",
    is_default: !!wf?.is_default,
    match_min: match.min_value != null ? String(match.min_value) : "",
    match_max: match.max_value != null ? String(match.max_value) : "",
    match_risks: match.risk_levels || [],
    match_types: match.contract_types || [],
    steps: (def.steps || []).map((s: any) => ({
      name: s.name || "",
      role: s.role || "legal",
      sla_hours: s.sla_hours ?? 48,
      cond_min: s.condition?.min_value != null ? String(s.condition.min_value) : "",
      cond_max: s.condition?.max_value != null ? String(s.condition.max_value) : "",
      cond_risks: (s.condition?.risk_levels || []).join(", "),
    })),
  };
}

function buildDefinition(form: WorkflowForm) {
  const definition: any = { parallel: false, steps: form.steps.map((s) => {
    const step: any = { name: s.name.trim(), role: s.role, sla_hours: Number(s.sla_hours) || 48 };
    const condition: any = {};
    if (s.cond_min !== "") condition.min_value = Number(s.cond_min);
    if (s.cond_max !== "") condition.max_value = Number(s.cond_max);
    const risks = s.cond_risks.split(",").map((r) => r.trim()).filter(Boolean);
    if (risks.length) condition.risk_levels = risks;
    if (Object.keys(condition).length) step.condition = condition;
    return step;
  }) };
  const match: any = {};
  if (form.match_min !== "") match.min_value = Number(form.match_min);
  if (form.match_max !== "") match.max_value = Number(form.match_max);
  if (form.match_risks.length) match.risk_levels = form.match_risks;
  if (form.match_types.length) match.contract_types = form.match_types;
  if (Object.keys(match).length) definition.match = match;
  return definition;
}

export default function WorkflowsPage() {
  const { user } = useAuth();
  const qc = useQueryClient();
  const canEdit = user?.role === "admin" || user?.role === "legal";
  const [editingId, setEditingId] = useState<string | "new" | null>(null);
  const [form, setForm] = useState<WorkflowForm | null>(null);

  const { data: workflows, isLoading, error, refetch, isFetching } = useQuery({
    queryKey: ["workflows"],
    queryFn: async () => (await api.get("/approvals/workflows")).data,
    enabled: canEdit,
  });

  const save = useMutation({
    mutationFn: async () => {
      if (!form) throw new Error("No form");
      const payload = {
        name: form.name.trim(),
        description: form.description.trim() || null,
        definition: buildDefinition(form),
        is_default: form.is_default,
      };
      if (editingId === "new") {
        return (await api.post("/approvals/workflows", payload)).data;
      }
      return (await api.patch(`/approvals/workflows/${editingId}`, payload)).data;
    },
    onSuccess: (wf: any) => {
      toast.success(editingId === "new" ? "Workflow created" : "Workflow updated");
      qc.invalidateQueries({ queryKey: ["workflows"] });
      setEditingId(wf.id);
      setForm(toForm(wf));
    },
    onError: (e: any) => toast.error(getErrorMessage(e, "Could not save workflow"), { duration: 7000 }),
  });

  if (!canEdit) {
    return (
      <div className="p-8 max-w-3xl mx-auto">
        <div className="card p-8 text-center">
          <AlertTriangle className="h-8 w-8 text-amber-500 mx-auto mb-2" />
          <h1 className="text-lg font-semibold text-slate-900">Workflow editor is restricted</h1>
          <p className="text-sm text-slate-500 mt-1">Only admin and legal users may manage approval workflows.</p>
        </div>
      </div>
    );
  }

  const startNew = () => {
    setEditingId("new");
    setForm({
      name: "", description: "", is_default: false,
      match_min: "", match_max: "", match_risks: [], match_types: [],
      steps: [
        { name: "Legal Review", role: "legal", sla_hours: 48, cond_min: "", cond_max: "", cond_risks: "" },
        { name: "Manager Review", role: "manager", sla_hours: 48, cond_min: "", cond_max: "", cond_risks: "" },
      ],
    });
  };

  const startEdit = (wf: any) => {
    setEditingId(wf.id);
    setForm(toForm(wf));
  };

  const updateStep = (index: number, patch: Partial<StepForm>) => {
    if (!form) return;
    setForm({ ...form, steps: form.steps.map((s, i) => i === index ? { ...s, ...patch } : s) });
  };

  const moveStep = (index: number, dir: number) => {
    if (!form) return;
    const target = index + dir;
    if (target < 0 || target >= form.steps.length) return;
    const steps = [...form.steps];
    [steps[index], steps[target]] = [steps[target], steps[index]];
    setForm({ ...form, steps });
  };

  return (
    <div className="p-4 md:p-8 max-w-screen-xl mx-auto space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900 flex items-center gap-2">
            <Workflow className="h-6 w-6 text-brand-600" /> Approval workflows
          </h1>
          <p className="text-slate-500 text-sm mt-1">
            Configure sequential approval steps and conditional routing. Steps stay sequential, roles stay unique,
            and every active chain stays bound to its contract version.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button className="btn btn-secondary text-sm" onClick={() => refetch()} disabled={isFetching}>
            <RotateCw className={`h-4 w-4 ${isFetching ? "animate-spin" : ""}`} /> Refresh
          </button>
          <button className="btn btn-primary text-sm" onClick={startNew}>
            <Plus className="h-4 w-4" /> New workflow
          </button>
        </div>
      </div>

      {isLoading && <div className="card p-8 text-center text-sm text-slate-500">Loading workflows...</div>}
      {error && !isLoading && (
        <div className="card p-8 text-center border-rose-200 bg-rose-50/40" role="alert">
          <p className="text-sm text-slate-700">{getErrorMessage(error, "Could not load workflows")}</p>
          <button className="btn btn-primary mt-3" onClick={() => refetch()}>Try again</button>
        </div>
      )}

      {!isLoading && !error && (
        <div className="grid grid-cols-1 lg:grid-cols-5 gap-5">
          <div className="lg:col-span-2 space-y-3">
            {(workflows ?? []).length === 0 && (
              <div className="card p-6 text-sm text-slate-500">No workflows found. Create the first one.</div>
            )}
            {(workflows ?? []).map((wf: any) => {
              const def = wf.definition || {};
              const match = def.match || {};
              return (
                <div key={wf.id} className={`card p-4 ${editingId === wf.id ? "border-brand-400 ring-2 ring-brand-100" : ""}`}>
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="font-semibold text-slate-900 text-sm flex items-center gap-2">
                        {wf.name}
                        {wf.is_default && <span className="badge bg-brand-50 text-brand-700 border-brand-200">default</span>}
                      </div>
                      <p className="text-xs text-slate-500 mt-1">{wf.description || "No description"}</p>
                    </div>
                    <button className="btn btn-secondary text-xs" onClick={() => startEdit(wf)}>
                      <Pencil className="h-3 w-3" /> Edit
                    </button>
                  </div>
                  <div className="mt-3 flex flex-wrap gap-1 text-[11px]">
                    {(def.steps || []).map((s: any, i: number) => (
                      <span key={i} className="px-2 py-0.5 rounded bg-slate-100 border border-slate-200 text-slate-700">
                        {i + 1}. {s.name} · {s.role.replace("_", "/")} · {s.sla_hours || 48}h
                        {s.condition ? " · conditional" : ""}
                      </span>
                    ))}
                  </div>
                  <div className="mt-2 text-[11px] text-slate-500">
                    {Object.keys(match).length
                      ? `Auto-applies when: ${Object.entries(match).map(([k, v]) => `${k} = ${Array.isArray(v) ? v.join("/") : v}`).join(", ")}`
                      : "No match rule: fallback workflow only"}
                  </div>
                </div>
              );
            })}
          </div>

          <div className="lg:col-span-3">
            {!form ? (
              <div className="card p-8 text-center text-sm text-slate-500">
                Select a workflow to edit, or create a new one.
              </div>
            ) : (
              <div className="card p-5 space-y-5">
                <div className="flex items-center justify-between">
                  <h2 className="text-lg font-semibold text-slate-900">
                    {editingId === "new" ? "New workflow" : "Edit workflow"}
                  </h2>
                  <button className="p-1 rounded hover:bg-slate-100" onClick={() => { setForm(null); setEditingId(null); }} aria-label="Close editor">
                    <X className="h-4 w-4" />
                  </button>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  <div>
                    <label className="label" htmlFor="wf-name">Name</label>
                    <input id="wf-name" className="input" value={form.name}
                      onChange={(e) => setForm({ ...form, name: e.target.value })} />
                  </div>
                  <div>
                    <label className="label" htmlFor="wf-desc">Description</label>
                    <input id="wf-desc" className="input" value={form.description}
                      onChange={(e) => setForm({ ...form, description: e.target.value })} />
                  </div>
                </div>
                <label className="flex items-center gap-2 text-sm text-slate-700">
                  <input type="checkbox" checked={form.is_default}
                    onChange={(e) => setForm({ ...form, is_default: e.target.checked })} />
                  Use as fallback default workflow
                </label>

                <div className="rounded-xl border border-slate-200 p-4">
                  <h3 className="text-sm font-semibold text-slate-900 mb-1">Automatic match rule (optional)</h3>
                  <p className="text-xs text-slate-500 mb-3">
                    A workflow with a match rule applies to contracts that meet all listed bounds. The most specific
                    matching workflow wins; workflows without a match rule are fallbacks. Leave all fields empty to
                    make this a fallback only.
                  </p>
                  <div className="grid grid-cols-2 gap-3 mb-3">
                    <div>
                      <label className="label" htmlFor="wf-min">Minimum value</label>
                      <input id="wf-min" type="number" min="0" className="input" value={form.match_min}
                        onChange={(e) => setForm({ ...form, match_min: e.target.value })} />
                    </div>
                    <div>
                      <label className="label" htmlFor="wf-max">Maximum value</label>
                      <input id="wf-max" type="number" min="0" className="input" value={form.match_max}
                        onChange={(e) => setForm({ ...form, match_max: e.target.value })} />
                    </div>
                  </div>
                  <div className="text-xs font-medium text-slate-600 mb-1">Risk levels</div>
                  <div className="flex flex-wrap gap-3 mb-3">
                    {RISK_LEVELS.map((r) => (
                      <label key={r} className="flex items-center gap-1.5 text-xs text-slate-700">
                        <input type="checkbox" checked={form.match_risks.includes(r)}
                          onChange={(e) => setForm({
                            ...form,
                            match_risks: e.target.checked
                              ? [...form.match_risks, r]
                              : form.match_risks.filter((x) => x !== r),
                          })} />
                        {r}
                      </label>
                    ))}
                  </div>
                  <div className="text-xs font-medium text-slate-600 mb-1">Contract types</div>
                  <div className="flex flex-wrap gap-3">
                    {CONTRACT_TYPE_OPTIONS.map((t) => (
                      <label key={t.value} className="flex items-center gap-1.5 text-xs text-slate-700">
                        <input type="checkbox" checked={form.match_types.includes(t.value)}
                          onChange={(e) => setForm({
                            ...form,
                            match_types: e.target.checked
                              ? [...form.match_types, t.value]
                              : form.match_types.filter((x) => x !== t.value),
                          })} />
                        {t.label}
                      </label>
                    ))}
                  </div>
                </div>

                <div>
                  <div className="flex items-center justify-between mb-2">
                    <h3 className="text-sm font-semibold text-slate-900">Sequential steps</h3>
                    <button className="btn btn-secondary text-xs" onClick={() => setForm({
                      ...form,
                      steps: [...form.steps, emptyStep(APPROVAL_ROLES.find((r) => !form.steps.some((s) => s.role === r.value))?.value || "legal")],
                    })} disabled={form.steps.length >= 10}>
                      <Plus className="h-3 w-3" /> Add step
                    </button>
                  </div>
                  <div className="space-y-3">
                    {form.steps.map((step, i) => (
                      <div key={i} className="rounded-xl border border-slate-200 p-4">
                        <div className="flex items-center justify-between mb-3">
                          <span className="text-xs font-bold text-slate-500 uppercase">Step {i + 1}</span>
                          <div className="flex items-center gap-1">
                            <button className="p-1 rounded hover:bg-slate-100" onClick={() => moveStep(i, -1)} disabled={i === 0} aria-label="Move step up">
                              <ArrowUp className="h-3.5 w-3.5" />
                            </button>
                            <button className="p-1 rounded hover:bg-slate-100" onClick={() => moveStep(i, 1)} disabled={i === form.steps.length - 1} aria-label="Move step down">
                              <ArrowDown className="h-3.5 w-3.5" />
                            </button>
                            <button className="p-1 rounded hover:bg-rose-50 text-rose-600" onClick={() => setForm({ ...form, steps: form.steps.filter((_, idx) => idx !== i) })} disabled={form.steps.length <= 1} aria-label="Remove step">
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        </div>
                        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                          <div>
                            <label className="label" htmlFor={`step-name-${i}`}>Step name</label>
                            <input id={`step-name-${i}`} className="input" value={step.name}
                              onChange={(e) => updateStep(i, { name: e.target.value })} />
                          </div>
                          <div>
                            <label className="label" htmlFor={`step-role-${i}`}>Required role</label>
                            <select id={`step-role-${i}`} className="input" value={step.role}
                              onChange={(e) => updateStep(i, { role: e.target.value })}>
                              {APPROVAL_ROLES.map((r) => (
                                <option key={r.value} value={r.value}>{r.label}</option>
                              ))}
                            </select>
                          </div>
                          <div>
                            <label className="label" htmlFor={`step-sla-${i}`}>SLA (hours)</label>
                            <input id={`step-sla-${i}`} type="number" min={1} max={720} className="input" value={step.sla_hours}
                              onChange={(e) => updateStep(i, { sla_hours: Number(e.target.value) })} />
                          </div>
                        </div>
                        <div className="mt-3 pt-3 border-t border-slate-100">
                          <div className="text-xs font-medium text-slate-600 mb-2">Step condition (optional: skip this step when the contract does not match)</div>
                          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                            <div>
                              <label className="label" htmlFor={`step-cmin-${i}`}>Minimum value</label>
                              <input id={`step-cmin-${i}`} type="number" min="0" className="input" value={step.cond_min}
                                onChange={(e) => updateStep(i, { cond_min: e.target.value })} />
                            </div>
                            <div>
                              <label className="label" htmlFor={`step-cmax-${i}`}>Maximum value</label>
                              <input id={`step-cmax-${i}`} type="number" min="0" className="input" value={step.cond_max}
                                onChange={(e) => updateStep(i, { cond_max: e.target.value })} />
                            </div>
                            <div>
                              <label className="label" htmlFor={`step-crisks-${i}`}>Risk levels</label>
                              <input id={`step-crisks-${i}`} className="input" placeholder="high, critical" value={step.cond_risks}
                                onChange={(e) => updateStep(i, { cond_risks: e.target.value })} />
                            </div>
                          </div>
                          <p className="text-[11px] text-slate-500 mt-1">
                            Empty means always apply. A condition can never skip every step; at least one step always remains.
                          </p>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-4">
                  <p className="text-xs text-slate-500">
                    Changes apply to new approval chains. Existing chains stay bound to their versions.
                  </p>
                  <button className="btn btn-primary text-sm" onClick={() => save.mutate()} disabled={save.isPending}>
                    <Save className="h-4 w-4" /> {save.isPending ? "Saving..." : "Save workflow"}
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
