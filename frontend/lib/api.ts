"use client";

import axios from "axios";
import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { User } from "./types";

const getApiBase = () => {
  if (typeof window !== "undefined") {
    const envUrl = process.env.NEXT_PUBLIC_API_URL;
    // If api URL is set and it's not localhost, use it directly
    if (envUrl && !envUrl.includes("localhost") && !envUrl.includes("127.0.0.1")) {
      return `${envUrl}/api/v1`;
    }
    // For localhost development, use the API proxy route
    return "/api/proxy";
  }
  // Server-side: use direct backend URL
  const envUrl = process.env.INTERNAL_API_URL || process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";
  return `${envUrl.replace("localhost", "127.0.0.1")}/api/v1`;
};

const API = getApiBase();
export const apiBaseUrl =
  typeof window !== "undefined"
    ? window.location.origin
    : (process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000").replace("localhost", "127.0.0.1");

export const api = axios.create({
  baseURL: API,
});

api.interceptors.request.use((config) => {
  const token = typeof window !== "undefined" ? localStorage.getItem("access_token") : null;
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

/** Reason the last session was terminated, shown by the login screen. */
let sessionInvalidatedMessage: string | null = null;

export function getSessionInvalidatedMessage() {
  return sessionInvalidatedMessage;
}

export function clearSessionInvalidatedMessage() {
  sessionInvalidatedMessage = null;
}

api.interceptors.response.use(
  (r) => r,
  (err) => {
    const status = err?.response?.status;

    // A 403 is NOT automatically fatal: it legitimately means "you may not view
    // this contract", and signing the user out for that would be wrong.
    //
    // The backend distinguishes the two cases with a machine-readable code.
    // Only these mean the stored identity itself can never succeed, from any
    // endpoint -- including a data endpoint like /analytics/summary, which is
    // where a stale session actually surfaces.
    const detail = err?.response?.data?.detail;
    const code = typeof detail === "object" && detail !== null ? detail.error : undefined;
    const SESSION_FATAL_CODES = ["ACCOUNT_NOT_PROVISIONED", "ACCOUNT_DISABLED"];
    const fatal = status === 401 || SESSION_FATAL_CODES.includes(String(code));

    if (fatal && typeof window !== "undefined") {
      if (code) {
        sessionInvalidatedMessage = detail.message;
      }
      localStorage.removeItem("access_token");
      localStorage.removeItem("refresh_token");
      if (!window.location.pathname.startsWith("/login")) {
        window.location.href = "/login";
      }
    }
    return Promise.reject(err);
  }
);

interface AuthState {
  user: User | null;
  accessToken: string | null;
  refreshToken: string | null;
  setSession: (user: User, access: string, refresh: string) => void;
  logout: () => void;
}

export const useAuth = create<AuthState>()(
  persist(
    (set) => ({
      user: null,
      accessToken: null,
      refreshToken: null,
      setSession: (user, access, refresh) => {
        if (typeof window !== "undefined") {
          localStorage.setItem("access_token", access);
          localStorage.setItem("refresh_token", refresh);
        }
        set({ user, accessToken: access, refreshToken: refresh });
      },
      logout: () => {
        if (typeof window !== "undefined") {
          const token = localStorage.getItem("access_token");
          const refresh = localStorage.getItem("refresh_token");
          if (token) {
            api
              .post("/auth/logout", { refresh_token: refresh }, {
                headers: { Authorization: `Bearer ${token}` },
              })
              .catch(() => {});
          }
          localStorage.removeItem("access_token");
          localStorage.removeItem("refresh_token");
        }
        set({ user: null, accessToken: null, refreshToken: null });
      },
    }),
    { name: "contracts-auth" }
  )
);

export async function login(email: string, password: string) {
  const r = await axios.post(`${API}/auth/login`, { email, password });
  return r.data as { access_token: string; refresh_token: string; user: User };
}

export async function fetchMe() {
  const r = await api.get("/auth/me");
  return r.data as User;
}

export function getErrorMessage(error: any, fallback = "An unexpected error occurred"): string {
  if (!error) return fallback;
  if (typeof error === "string") return error;
  
  const data = error?.response?.data;
  if (data) {
    if (typeof data === "string") return data;
    if (typeof data?.detail === "string") return data.detail;
    if (data?.detail && typeof data.detail === "object") {
      if (typeof data.detail.message === "string") return data.detail.message;
      if (typeof data.detail.error === "string") return data.detail.error;
      try {
        return JSON.stringify(data.detail);
      } catch {
        // ignore
      }
    }
    if (typeof data?.message === "string") return data.message;
    if (typeof data?.error === "string") return data.error;
  }
  
  if (typeof error?.message === "string") return error.message;
  
  try {
    return JSON.stringify(error);
  } catch {
    return fallback;
  }
}
