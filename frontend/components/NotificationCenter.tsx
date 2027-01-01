"use client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Bell, CheckCircle2, AlertTriangle, Info, X, CheckCheck,
} from "lucide-react";
import { api, useAuth } from "@/lib/api";
import { getSupabaseClient } from "@/lib/supabase";
import { NotificationItem, formatTrackingDate } from "@/lib/tracking";

function tone(level: string) {
  if (level === "error") return { icon: AlertTriangle, cls: "text-rose-500" };
  if (level === "warning") return { icon: AlertTriangle, cls: "text-amber-500" };
  if (level === "success") return { icon: CheckCircle2, cls: "text-emerald-500" };
  return { icon: Info, cls: "text-blue-500" };
}

export default function NotificationCenter() {
  const qc = useQueryClient();
  const router = useRouter();
  const { user } = useAuth();
  const [isOpen, setIsOpen] = useState(false);

  const { data } = useQuery({
    queryKey: ["notifications"],
    queryFn: async () => (await api.get("/notifications", { params: { limit: 30 } })).data,
    refetchInterval: 60_000,
    enabled: Boolean(user),
  });

  const notifications: NotificationItem[] = data?.notifications ?? [];
  const unreadCount: number = data?.unread_count ?? 0;

  // Database-backed realtime: committed notification rows are pushed to this
  // user only (RLS on notifications), so the bell never shows another user's
  // alert. The backend WebSocket is kept as a fallback for deployments where
  // Supabase realtime is not enabled.
  useEffect(() => {
    if (!user?.id) return;
    const supabase = getSupabaseClient();
    const channel = supabase
      ? supabase
          .channel(`clm-notifications-${user.id}`)
          .on(
            "postgres_changes",
            {
              event: "*",
              schema: "public",
              table: "notifications",
              filter: `user_id=eq.${user.id}`,
            },
            () => qc.invalidateQueries({ queryKey: ["notifications"] })
          )
          .subscribe()
      : null;

    let active = true;
    let socket: WebSocket | null = null;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const connect = () => {
      if (!active || typeof window === "undefined") return;
      const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
      const host = window.location.hostname || "localhost";
      const token = localStorage.getItem("access_token");
      const tokenQuery = token ? `?token=${encodeURIComponent(token)}` : "";
      try {
        socket = new WebSocket(`${protocol}//${host}:8000/api/v1/ws/notifications${tokenQuery}`);
        socket.onmessage = (event) => {
          try {
            const payload = JSON.parse(event.data);
            if (payload.event === "notifications_updated" || payload.event === "tracking_updated") {
              qc.invalidateQueries({ queryKey: ["notifications"] });
            }
          } catch (_) {}
        };
        socket.onclose = () => {
          if (active) timer = setTimeout(connect, 5000);
        };
        socket.onerror = () => {
          try {
            socket?.close();
          } catch (_) {}
        };
      } catch (_) {
        timer = setTimeout(connect, 5000);
      }
    };
    connect();

    return () => {
      active = false;
      if (timer) clearTimeout(timer);
      if (channel && supabase) supabase.removeChannel(channel);
      if (socket) {
        try {
          socket.close();
        } catch (_) {}
      }
    };
  }, [user?.id, qc]);

  const sorted = useMemo(
    () =>
      [...notifications].sort((a, b) =>
        (b.created_at || "").localeCompare(a.created_at || "")
      ),
    [notifications]
  );

  const openNotification = async (n: NotificationItem) => {
    if (!n.is_read) {
      try {
        await api.post(`/notifications/${n.id}/read`);
        qc.invalidateQueries({ queryKey: ["notifications"] });
        qc.invalidateQueries({ queryKey: ["my-dashboard"] });
      } catch (_) {}
    }
    setIsOpen(false);
    if (n.link) router.push(n.link);
    else if (n.contract_id) router.push(`/tracking/${n.contract_id}`);
  };

  const markAllRead = async () => {
    try {
      await api.post("/notifications/read-all");
      qc.invalidateQueries({ queryKey: ["notifications"] });
      qc.invalidateQueries({ queryKey: ["my-dashboard"] });
    } catch (_) {}
  };

  return (
    <div className="relative">
      <button
        onClick={() => setIsOpen(!isOpen)}
        className="relative p-2 rounded-xl text-slate-600 hover:text-slate-900 hover:bg-slate-100 transition-colors"
        title="Notifications"
      >
        <Bell className="h-5 w-5" />
        {unreadCount > 0 && (
          <span className="absolute top-1 right-1 h-4 min-w-4 px-1 bg-rose-500 text-white text-[10px] font-bold rounded-full flex items-center justify-center">
            {unreadCount > 9 ? "9+" : unreadCount}
          </span>
        )}
      </button>

      {isOpen && (
        <div className="absolute right-0 mt-2 w-80 sm:w-96 bg-white rounded-2xl shadow-2xl border border-slate-200 z-50 overflow-hidden">
          <div className="px-4 py-3 border-b border-slate-100 flex items-center justify-between bg-slate-50/50">
            <div className="flex items-center gap-2">
              <Bell className="h-4 w-4 text-brand-600" />
              <span className="font-bold text-sm text-slate-900">Notifications</span>
              {unreadCount > 0 && (
                <span className="badge bg-brand-50 text-brand-700 border-brand-200 text-[10px]">
                  {unreadCount} new
                </span>
              )}
            </div>
            <div className="flex items-center gap-2">
              {unreadCount > 0 && (
                <button
                  onClick={markAllRead}
                  title="Mark all read"
                  className="text-slate-400 hover:text-brand-600"
                >
                  <CheckCheck className="h-4 w-4" />
                </button>
              )}
              <button onClick={() => setIsOpen(false)} className="text-slate-400 hover:text-slate-600">
                <X className="h-4 w-4" />
              </button>
            </div>
          </div>

          <div className="max-h-96 overflow-y-auto divide-y divide-slate-100">
            {sorted.length === 0 ? (
              <div className="py-10 text-center text-slate-400 text-xs">
                No notifications yet. Lifecycle updates will appear here.
              </div>
            ) : (
              sorted.map((n) => {
                const t = tone(n.level);
                return (
                  <button
                    key={n.id}
                    onClick={() => openNotification(n)}
                    className={`w-full text-left p-3.5 hover:bg-slate-50 transition-colors flex gap-3 ${
                      n.is_read ? "" : "bg-brand-50/30"
                    }`}
                  >
                    <div className="shrink-0 mt-0.5">
                      <t.icon className={`h-4 w-4 ${t.cls}`} />
                    </div>
                    <div className="flex-1 min-w-0">
                      <div className="text-xs font-semibold text-slate-900 truncate">{n.title}</div>
                      <div className="text-xs text-slate-500 mt-0.5 leading-relaxed line-clamp-2">
                        {n.description}
                      </div>
                      <div className="text-[10px] text-slate-400 mt-1">
                        {formatTrackingDate(n.created_at)}
                      </div>
                    </div>
                    {!n.is_read && <span className="h-2 w-2 rounded-full bg-brand-600 mt-1.5 shrink-0" />}
                  </button>
                );
              })
            )}
          </div>
        </div>
      )}
    </div>
  );
}
