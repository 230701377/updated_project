"use client";

import { useEffect, useState, useCallback } from "react";
import { useRouter } from "next/navigation";
import {
  fetchCustomerNotifications,
  markCustomerNotificationRead,
  type CustomerNotifications,
} from "@/lib/customer";
import { useAuth } from "@/lib/api";
import { formatDateTime } from "@/lib/utils";
import { Bell, Check, RefreshCw, FileText, AlertCircle, CheckCircle, XCircle } from "lucide-react";

export default function CustomerNotificationsPage() {
  const router = useRouter();
  const { user } = useAuth();

  const [notifications, setNotifications] = useState<CustomerNotifications | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showUnreadOnly, setShowUnreadOnly] = useState(false);

  const load = useCallback(async () => {
    try {
      setLoading(true);
      setError(null);
      const data = await fetchCustomerNotifications({ unread: showUnreadOnly });
      setNotifications(data);
    } catch (err: any) {
      setError(getErrorMessage(err, "Unable to load notifications"));
    } finally {
      setLoading(false);
    }
  }, [showUnreadOnly]);

  useEffect(() => {
    load();
  }, [load]);

  const refresh = async () => {
    setRefreshing(true);
    await load();
    setRefreshing(false);
  };

  const markRead = async (id: string) => {
    try {
      await markCustomerNotificationRead(id);
      setNotifications((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          notifications: prev.notifications.map((n) =>
            n.id === id ? { ...n, is_read: true } : n
          ),
          unread_count: Math.max(0, (prev.unread_count ?? 0) - 1),
        };
      });
    } catch {
      // Mark-read is best-effort; the server is authoritative.
    }
  };

  const markAllRead = async () => {
    const ids = (notifications?.notifications ?? [])
      .filter((n) => !n.is_read)
      .map((n) => n.id);
    await Promise.all(ids.map((id) => markRead(id)));
  };

  const unreadCount = notifications?.unread_count ?? 0;

  return (
    <div className="px-6 py-8">
      <div className="mb-6 flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold text-slate-900">Notifications</h1>
          <p className="text-slate-500 mt-1">
            Updates about your contracts and approval stages.
          </p>
        </div>
        <div className="flex items-center gap-3">
          {unreadCount > 0 && (
            <button
              onClick={markAllRead}
              className="inline-flex items-center gap-1 text-sm text-brand-600 hover:text-brand-700"
            >
              <Check className="h-4 w-4" />
              Mark all read
            </button>
          )}
          <button
            onClick={refresh}
            className="inline-flex items-center gap-2 px-3 py-2 rounded-md text-sm text-slate-600 hover:bg-slate-100 disabled:opacity-50"
            disabled={refreshing}
          >
            <RefreshCw className={`h-4 w-4 ${refreshing ? "animate-spin" : ""}`} />
            Refresh
          </button>
        </div>
      </div>

      <div className="card mb-6">
        <div className="card-body flex items-center gap-4">
          <div className="inline-flex items-center justify-center h-10 w-10 rounded-full bg-brand-100 text-brand-700">
            <Bell className="h-5 w-5" />
          </div>
          <div>
            <div className="text-2xl font-bold text-slate-900">{unreadCount}</div>
            <div className="text-sm text-slate-500">
              {unreadCount === 1 ? "Unread notification" : "Unread notifications"}
            </div>
          </div>
          <div className="h-6 w-px bg-slate-200" />
          <label className="flex items-center gap-2 text-sm text-slate-600 cursor-pointer">
            <input
              type="checkbox"
              checked={showUnreadOnly}
              onChange={(e) => setShowUnreadOnly(e.target.checked)}
              className="h-4 w-4 rounded border-slate-300 text-brand-600 focus:ring-brand-500"
            />
            Show unread only
          </label>
        </div>
      </div>

      {error && !notifications && (
        <div className="card">
          <div className="card-body text-center">
            <div className="text-slate-500 mb-3">{error}</div>
            <button onClick={refresh} className="btn btn-primary">
              Retry
            </button>
          </div>
        </div>
      )}

      {notifications && notifications.notifications?.length === 0 && !loading && (
        <div className="card">
          <div className="card-body text-center py-10">
            <Bell className="h-10 w-10 text-slate-300 mx-auto mb-3" />
            <div className="text-slate-500">No notifications yet.</div>
          </div>
        </div>
      )}          {notifications && notifications.notifications?.length && notifications.notifications.length > 0 && (
        <div className="card">
          <div className="space-y-2">
            {notifications.notifications.map((n) => (
              <NotificationItem
                key={n.id}
                notification={n}
                onMarkRead={() => markRead(n.id)}
              />
            ))}
          </div>

          {/* Pagination summary disabled pending backend pagination support. */}
        </div>
      )}

      <div className="mt-6 text-center text-sm text-slate-500">
        Notification history is provided by the backend and reflects real contract events.
      </div>
    </div>
  );
}

function NotificationItem({
  notification,
  onMarkRead,
}: {
  notification: CustomerNotifications["notifications"][0];
  onMarkRead: () => void;
}) {
  const Icon = notificationIcon(notification.level);

  return (
    <div
      className={`flex gap-3 p-4 rounded-lg border ${
        notification.is_read
          ? "border-slate-200 bg-white"
          : "border-brand-200 bg-brand-50"
      }`}
    >
      <div className={`mt-0.5 ${notification.is_read ? "text-slate-400" : "text-brand-600"}`}>
        <Icon className="h-5 w-5" />
      </div>
      <div className="flex-1 min-w-0">
        <div className="flex items-start justify-between gap-2">
          <div className="font-medium text-slate-900 text-sm">{notification.title}</div>
          {!notification.is_read && (
            <button
              onClick={onMarkRead}
              className="inline-flex items-center gap-1 text-xs text-brand-600 hover:text-brand-700 shrink-0"
            >
              <Check className="h-3 w-3" />
              Mark read
            </button>
          )}
        </div>
        <div className="text-sm text-slate-500 mt-1">{notification.body}</div>
        <div className="text-xs text-slate-400 mt-2">
          {formatDateTime(notification.created_at)}
        </div>
      </div>
    </div>
  );
}

function notificationIcon(level: string) {
  if (level === "success" || level === "info") return CheckCircle;
  if (level === "warning") return AlertCircle;
  if (level === "error" || level === "changes_requested") return XCircle;
  return Bell;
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
