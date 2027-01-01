"use client";

/**
 * Authenticated realtime channel for the customer portal.
 *
 * The backend socket is keyed by the JWT's user id, so a customer only ever
 * receives events addressed to them. The hook reconnects with exponential
 * backoff and stops retrying on 4401/4403 (auth or permission refusal), which
 * a retry could never fix.
 */

import { useEffect, useRef, useState } from "react";

export interface CustomerRealtimeEvent {
  event: string;
  contract_id?: string | null;
  [key: string]: unknown;
}

function resolveWsBase(): string {
  const configured = process.env.NEXT_PUBLIC_API_URL;
  if (configured) {
    try {
      const url = new URL(configured);
      return `${url.protocol === "https:" ? "wss" : "ws"}://${url.host}`;
    } catch {
      // Not an absolute URL; fall through to the local default.
    }
  }
  if (typeof window !== "undefined") {
    const protocol = window.location.protocol === "https:" ? "wss" : "ws";
    return `${protocol}://${window.location.hostname}:8000`;
  }
  return "ws://127.0.0.1:8000";
}

export function useCustomerRealtime(
  onEvent: (event: CustomerRealtimeEvent) => void,
  enabled = true
) {
  const [connected, setConnected] = useState(false);
  const handlerRef = useRef(onEvent);
  handlerRef.current = onEvent;

  useEffect(() => {
    if (!enabled || typeof window === "undefined") return;

    const token = localStorage.getItem("access_token");
    if (!token) return;

    let socket: WebSocket | null = null;
    let closed = false;
    let attempts = 0;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;

    const scheduleReconnect = () => {
      if (closed) return;
      const delay = Math.min(15000, 1000 * 2 ** attempts);
      attempts += 1;
      retryTimer = setTimeout(connect, delay);
    };

    const connect = () => {
      if (closed) return;
      try {
        socket = new WebSocket(
          `${resolveWsBase()}/api/v1/ws/notifications?token=${encodeURIComponent(token)}`
        );
      } catch {
        scheduleReconnect();
        return;
      }

      socket.onopen = () => {
        attempts = 0;
        setConnected(true);
      };

      socket.onmessage = (message) => {
        try {
          const data = JSON.parse(message.data) as CustomerRealtimeEvent;
          if (!data || data.event === "connected" || data.event === "pong") return;
          handlerRef.current(data);
        } catch {
          // Ignore malformed frames; the server remains authoritative.
        }
      };

      socket.onclose = (event) => {
        setConnected(false);
        socket = null;
        if (event.code === 4401 || event.code === 4403) return;
        scheduleReconnect();
      };

      socket.onerror = () => {
        try {
          socket?.close();
        } catch {
          // ignored
        }
      };
    };

    connect();

    return () => {
      closed = true;
      if (retryTimer) clearTimeout(retryTimer);
      try {
        socket?.close();
      } catch {
        // ignored
      }
    };
  }, [enabled]);

  return { connected };
}
