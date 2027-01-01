"use client";

import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { api, getErrorMessage } from "@/lib/api";
import toast from "react-hot-toast";
import { Plus, Shield, Pencil, X, AlertTriangle } from "lucide-react";
import { roleLabel, formatDateTime } from "@/lib/utils";
import { ASSIGNABLE_ROLES } from "@/lib/roles";

export default function UsersAdminPage() {
  const qc = useQueryClient();
  const { data: users, isLoading, error, refetch } = useQuery({
    queryKey: ["users"],
    queryFn: async () => (await api.get("/auth/users")).data,
  });
  const [showNew, setShowNew] = useState(false);
  const [editing, setEditing] = useState<any | null>(null);
  const [form, setForm] = useState<any>({
    email: "", full_name: "", password: "", role: "contract_user", department: "",
  });
  const [editForm, setEditForm] = useState<any>({});

  const create = useMutation({
    mutationFn: async (p: any) => (await api.post("/auth/users", p)).data,
    onSuccess: () => {
      toast.success("User created");
      qc.invalidateQueries({ queryKey: ["users"] });
      setShowNew(false);
      setForm({ email: "", full_name: "", password: "", role: "contract_user", department: "" });
    },
    onError: (e: any) => toast.error(getErrorMessage(e, "Failed to create user")),
  });

  const update = useMutation({
    mutationFn: async ({ id, payload }: { id: string; payload: any }) =>
      (await api.patch(`/auth/users/${id}`, payload)).data,
    onSuccess: () => {
      toast.success("User updated");
      qc.invalidateQueries({ queryKey: ["users"] });
      setEditing(null);
    },
    onError: (e: any) => toast.error(getErrorMessage(e, "Failed to update user")),
  });

  const openEdit = (u: any) => {
    setEditing(u);
    setEditForm({
      full_name: u.full_name || "",
      role: u.role,
      department: u.department || "",
      is_active: !!u.is_active,
    });
  };

  const list = users ?? [];

  return (
    <div className="p-4 md:p-8 max-w-screen-2xl mx-auto">
      <div className="flex flex-wrap items-center justify-between gap-3 mb-6">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900 flex items-center gap-2">
            <Shield className="h-6 w-6 text-brand-600" />
            Users &amp; Roles
          </h1>
          <p className="text-slate-500 text-sm mt-1">
            Manage the people, roles and departments in your contract management system.
          </p>
        </div>
        <button className="btn btn-primary" onClick={() => setShowNew(true)}>
          <Plus className="h-4 w-4" /> Add user
        </button>
      </div>

      {isLoading && (
        <div className="card p-8 text-center text-sm text-slate-500" aria-busy="true">Loading users...</div>
      )}
      {error && !isLoading && (
        <div className="card p-8 text-center border-rose-200 bg-rose-50/40" role="alert">
          <AlertTriangle className="h-8 w-8 text-rose-500 mx-auto mb-2" />
          <p className="text-sm text-slate-700">{getErrorMessage(error, "Could not load users")}</p>
          <button className="btn btn-primary mt-3" onClick={() => refetch()}>Try again</button>
        </div>
      )}
      {!isLoading && !error && list.length === 0 && (
        <div className="card p-10 text-center text-sm text-slate-500">No users found.</div>
      )}

      {!isLoading && !error && list.length > 0 && (
        <div className="card overflow-x-auto">
          <table className="w-full text-sm min-w-[760px]">
            <thead className="bg-slate-50 text-slate-600 text-xs uppercase">
              <tr>
                <th className="text-left px-5 py-3 font-semibold">Name</th>
                <th className="text-left px-5 py-3 font-semibold">Email</th>
                <th className="text-left px-5 py-3 font-semibold">Role</th>
                <th className="text-left px-5 py-3 font-semibold">Department</th>
                <th className="text-left px-5 py-3 font-semibold">Created</th>
                <th className="text-left px-5 py-3 font-semibold">Status</th>
                <th className="text-right px-5 py-3 font-semibold">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {list.map((u: any) => (
                <tr key={u.id}>
                  <td className="px-5 py-3 font-medium">{u.full_name}</td>
                  <td className="px-5 py-3 text-slate-700">{u.email}</td>
                  <td className="px-5 py-3">{roleLabel(u.role)}</td>
                  <td className="px-5 py-3 text-slate-700">{u.department || "—"}</td>
                  <td className="px-5 py-3 text-slate-500">{formatDateTime(u.created_at)}</td>
                  <td className="px-5 py-3">
                    <span className={`badge ${u.is_active ? "bg-emerald-100 text-emerald-800 border-emerald-200" : "bg-slate-100 text-slate-700 border-slate-200"}`}>
                      {u.is_active ? "active" : "inactive"}
                    </span>
                  </td>
                  <td className="px-5 py-3 text-right">
                    <button className="btn btn-secondary text-xs" onClick={() => openEdit(u)}>
                      <Pencil className="h-3 w-3" /> Edit
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {showNew && (
        <div className="fixed inset-0 bg-slate-900/40 flex items-center justify-center p-4 z-50"
          role="dialog" aria-modal="true" aria-label="New user">
          <div className="card w-full max-w-md p-6">
            <div className="flex items-center justify-between mb-4">
              <h2 className="text-lg font-semibold">New user</h2>
              <button className="p-1 rounded hover:bg-slate-100" onClick={() => setShowNew(false)} aria-label="Close">
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="space-y-3">
              <div>
                <label className="label" htmlFor="nu-name">Full name</label>
                <input id="nu-name" className="input" value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} />
              </div>
              <div>
                <label className="label" htmlFor="nu-email">Email</label>
                <input id="nu-email" type="email" className="input" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="label" htmlFor="nu-role">Role</label>
                  <select id="nu-role" className="input" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
                    {ASSIGNABLE_ROLES.map((r) => (
                      <option key={r} value={r}>{roleLabel(r)}</option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="label" htmlFor="nu-dept">Department</label>
                  <input id="nu-dept" className="input" value={form.department} onChange={(e) => setForm({ ...form, department: e.target.value })} />
                </div>
              </div>
              <div>
                <label className="label" htmlFor="nu-pass">Initial password</label>
                <input id="nu-pass" type="password" className="input" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
                <p className="text-xs text-slate-500 mt-1">At least 8 characters.</p>
              </div>
            </div>
            <div className="mt-5 flex justify-end gap-2">
              <button className="btn btn-secondary" onClick={() => setShowNew(false)}>Cancel</button>
              <button className="btn btn-primary" onClick={() => create.mutate(form)} disabled={create.isPending}>
                {create.isPending ? "Creating..." : "Create"}
              </button>
            </div>
          </div>
        </div>
      )}

      {editing && (
        <div className="fixed inset-0 bg-slate-900/40 flex items-center justify-center p-4 z-50"
          role="dialog" aria-modal="true" aria-label="Edit user">
          <div className="card w-full max-w-md p-6">
            <div className="flex items-center justify-between mb-1">
              <h2 className="text-lg font-semibold">Edit user</h2>
              <button className="p-1 rounded hover:bg-slate-100" onClick={() => setEditing(null)} aria-label="Close">
                <X className="h-4 w-4" />
              </button>
            </div>
            <p className="text-xs text-slate-500 mb-4">{editing.email}</p>
            <div className="space-y-3">
              <div>
                <label className="label" htmlFor="eu-name">Full name</label>
                <input id="eu-name" className="input" value={editForm.full_name}
                  onChange={(e) => setEditForm({ ...editForm, full_name: e.target.value })} />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="label" htmlFor="eu-role">Role</label>
                  <select id="eu-role" className="input" value={editForm.role}
                    onChange={(e) => setEditForm({ ...editForm, role: e.target.value })}>
                    {ASSIGNABLE_ROLES.map((r) => (
                      <option key={r} value={r}>{roleLabel(r)}</option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="label" htmlFor="eu-dept">Department</label>
                  <input id="eu-dept" className="input" value={editForm.department}
                    onChange={(e) => setEditForm({ ...editForm, department: e.target.value })} />
                </div>
              </div>
              <label className="flex items-center gap-2 text-sm text-slate-700">
                <input type="checkbox" checked={editForm.is_active}
                  onChange={(e) => setEditForm({ ...editForm, is_active: e.target.checked })} />
                Account is active
              </label>
            </div>
            <div className="mt-5 flex justify-end gap-2">
              <button className="btn btn-secondary" onClick={() => setEditing(null)}>Cancel</button>
              <button className="btn btn-primary" disabled={update.isPending}
                onClick={() => update.mutate({ id: editing.id, payload: editForm })}>
                {update.isPending ? "Saving..." : "Save changes"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
