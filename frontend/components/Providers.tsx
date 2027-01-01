"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";

export function Providers({ children }: { children: React.ReactNode }) {
  const [client] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 30_000,
            refetchOnWindowFocus: false,

            // Transient network failures must not surface as hard errors.
            // The backend runs with --reload in development, so an in-flight
            // request can be reset (ECONNRESET) at any moment; previously a
            // single failure replaced entire pages with an error screen.
            retry: (failureCount, error) => {
              // Never retry client errors: 401/403/404 will not fix themselves
              // and retrying them just delays the real error.
              const status = (error as any)?.response?.status;
              if (status && status >= 400 && status < 500) return false;

              // Retry transient failures up to 3 times with backoff.
              return failureCount < 3;
            },
            retryDelay: (attempt) => Math.min(1000 * 2 ** attempt, 8000),
          },
          mutations: {
            retry: false,
          },
        },
      })
  );
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}