"use client";

import { useEffect, useSyncExternalStore } from "react";
import { useRouter } from "next/navigation";

/**
 * Client-side session.
 *
 * The API issues a short-lived signed session token after verifying the Google ID
 * token. It is sent as `Authorization: Bearer <token>`; the backend derives the user
 * from it. Nothing here is trusted by the server: `user` is only used for display and
 * for hiding buttons, and every permission is re-checked by the API.
 */
export interface SessionUser {
  user_id: number;
  email: string;
  name: string;
  is_admin: boolean;
}

export interface Session {
  token: string;
  expires_at: number; // unix seconds
  user: SessionUser;
}

const SESSION_KEY = "bits_lf_session";
const LEGACY_KEY = "bits_lf_user"; // pre-upgrade {user_id, email}; no token, so unusable

const listeners = new Set<() => void>();
let cache: { raw: string | null; value: Session | null } = { raw: null, value: null };

function isBrowser() {
  return typeof window !== "undefined";
}

function emit() {
  listeners.forEach((fn) => fn());
}

export function getSession(): Session | null {
  if (!isBrowser()) return null;
  let raw: string | null = null;
  try {
    raw = window.localStorage.getItem(SESSION_KEY);
  } catch {
    return null;
  }
  if (raw !== cache.raw) {
    let value: Session | null = null;
    try {
      const parsed = raw ? (JSON.parse(raw) as Session) : null;
      value = parsed?.token && parsed?.user ? parsed : null;
    } catch {
      value = null;
    }
    cache = { raw, value };
  }
  if (cache.value && cache.value.expires_at * 1000 <= Date.now()) return null;
  return cache.value;
}

export function storeSession(session: Session): void {
  if (!isBrowser()) return;
  window.localStorage.setItem(SESSION_KEY, JSON.stringify(session));
  window.localStorage.removeItem(LEGACY_KEY);
  emit();
}

export function clearSession(): void {
  if (!isBrowser()) return;
  window.localStorage.removeItem(SESSION_KEY);
  window.localStorage.removeItem(LEGACY_KEY);
  emit();
}

export function getToken(): string | null {
  return getSession()?.token ?? null;
}

export function isLoggedIn(): boolean {
  return getSession() !== null;
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  const onStorage = (e: StorageEvent) => {
    if (e.key === SESSION_KEY || e.key === null) listener();
  };
  window.addEventListener("storage", onStorage); // logout in another tab
  return () => {
    listeners.delete(listener);
    window.removeEventListener("storage", onStorage);
  };
}

/** Current session; `null` during server render and the first client render. */
export function useSession(): Session | null {
  return useSyncExternalStore(subscribe, getSession, () => null);
}

const noopSubscribe = () => () => {};

/** False during SSR and hydration, true afterwards (avoids hydration mismatches). */
export function useHydrated(): boolean {
  return useSyncExternalStore(noopSubscribe, () => true, () => false);
}

/** Redirects to the sign-in page when there is no valid session. */
export function useRequireAuth(): Session | null {
  const session = useSession();
  const hydrated = useHydrated();
  const router = useRouter();
  useEffect(() => {
    if (hydrated && !session) router.replace("/");
  }, [hydrated, session, router]);
  return session;
}
