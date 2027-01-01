import { useAuth } from "./api";

/**
 * Returns true when a non-expired access token exists in the current session
 * store. Used by the customer portal layout so it can render a loading shell
 * before the auth state has been hydrated.
 */
export function accessTokenExists(): string | null {
  if (typeof window === "undefined") {
    return null;
  }
  return localStorage.getItem("access_token");
}

/**
 * Lightweight guard helper that returns the current access token if one is
 * present in the React auth store or browser storage.
 */
export function currentToken(): string | null {
  if (typeof window === "undefined") {
    return null;
  }
  const state = useAuth.getState();
  return state.accessToken ?? localStorage.getItem("access_token");
}
