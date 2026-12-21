import { clearSession, getToken, type Session, type SessionUser } from "@/lib/auth";

/* =========================
   CONFIG + TRANSPORT
========================= */

// Public by design: the API origin is not a secret. Never put secrets in NEXT_PUBLIC_*.
const BASE_URL = (process.env.NEXT_PUBLIC_API_BASE ?? "").replace(/\/+$/, "");

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

type ValidationIssue = { msg?: string; loc?: (string | number)[] };

function messageFrom(body: unknown, status: number): string {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string" && detail) return detail;
  if (Array.isArray(detail) && detail.length) {
    const first = detail[0] as ValidationIssue;
    const field = first.loc?.[first.loc.length - 1];
    return field ? `${String(field).replace(/_/g, " ")}: ${first.msg}` : first.msg ?? "Invalid input";
  }
  if (status >= 500) return "The server had a problem. Please try again in a moment.";
  return `Request failed (${status})`;
}

interface RequestOptions extends Omit<RequestInit, "body"> {
  body?: BodyInit | object;
  auth?: boolean;
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { auth = true, body, headers, ...rest } = options;
  if (!BASE_URL) throw new ApiError("NEXT_PUBLIC_API_BASE is not configured", 0);

  const finalHeaders = new Headers(headers);
  let finalBody: BodyInit | undefined;
  if (body instanceof FormData || typeof body === "string" || body === undefined) {
    finalBody = body as BodyInit | undefined;
  } else {
    finalHeaders.set("Content-Type", "application/json");
    finalBody = JSON.stringify(body);
  }
  if (auth) {
    const token = getToken();
    if (token) finalHeaders.set("Authorization", `Bearer ${token}`);
  }

  let res: Response;
  try {
    res = await fetch(`${BASE_URL}${path}`, { ...rest, headers: finalHeaders, body: finalBody });
  } catch {
    throw new ApiError("Could not reach the server. Check your connection and try again.", 0);
  }

  let parsed: unknown = null;
  const text = await res.text();
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = null;
    }
  }

  if (!res.ok) {
    if (res.status === 401 && auth) clearSession(); // expired/invalid session -> sign in again
    throw new ApiError(messageFrom(parsed, res.status), res.status);
  }
  return parsed as T;
}

/** Legacy rows store "/uploads/x.jpg" (served by the API); new rows store a full CDN URL. */
export function resolveImageUrl(url: string | null | undefined): string | null {
  if (!url) return null;
  if (/^https?:\/\//i.test(url)) return url;
  return `${BASE_URL}${url.startsWith("/") ? "" : "/"}${url}`;
}

/* =========================
   TYPES (mirror backend/schemas.py)
========================= */

export type ItemStatus = "FOUND" | "CLAIMED" | "RETURNED" | "ARCHIVED";
export type ClaimStatus = "ACTIVE" | "CANCELLED" | "EXPIRED" | "COMPLETED";

export interface Item {
  item_id: number;
  item_name: string;
  description: string | null;
  location_found: string;
  date_found: string;
  image_url: string | null;
  thumbnail_url: string | null;
  category_id: number;
  category_name: string;
  status: ItemStatus;
  created_at: string;
  reporter_name: string;
  reporter_phone: string | null;
  reporter_room: string | null;
  reporter_email?: string | null;
  is_owner: boolean;
}

export interface ClaimForReporter {
  claim_id: number;
  claim_status: ClaimStatus;
  claimant_name: string;
  claimant_email: string;
  claimant_phone: string;
  claimant_room: string;
  claimant_id_number_masked: string | null;
  claimed_at: string;
  expires_at: string | null;
}

export interface MyItem extends Item {
  archived_at: string | null;
  claim: ClaimForReporter | null;
}

export interface PublicClaim {
  claim_id: number;
  item_id: number;
  item_name: string;
  image_url: string | null;
  thumbnail_url: string | null;
  claimant_name: string;
  claim_status: ClaimStatus;
  claim_date: string;
  claimed_at: string;
  expires_at: string | null;
  is_mine: boolean;
}

export interface MyClaim {
  claim_id: number;
  item_id: number;
  item_name: string;
  image_url: string | null;
  thumbnail_url: string | null;
  claim_status: ClaimStatus;
  claim_date: string;
  claimed_at: string;
  expires_at: string | null;
  phone_number: string;
  room_number: string;
  id_number: string | null;
  reporter_name: string;
  reporter_phone: string | null;
  reporter_room: string | null;
  reporter_email: string | null;
}

export interface Category {
  category_id: number;
  category_name: string;
}

export interface AuthResponse {
  access_token: string;
  token_type: "bearer";
  expires_at: number;
  user: SessionUser;
}

export interface FilterParams {
  category?: string;
  days?: number;
  location?: string;
  search?: string;
}

export const PAGE_SIZE = 30;

/* =========================
   AUTH
========================= */

export async function googleLogin(idToken: string): Promise<Session> {
  const res = await request<AuthResponse>("/api/auth/google", {
    method: "POST",
    body: { id_token: idToken },
    auth: false,
  });
  return { token: res.access_token, expires_at: res.expires_at, user: res.user };
}

/* =========================
   CATEGORIES
========================= */

let categoriesPromise: Promise<Category[]> | null = null;

/** Categories come from the database (no more hard-coded copy in the frontend). */
export function getCategories(): Promise<Category[]> {
  categoriesPromise ??= request<Category[]>("/api/categories", { auth: false }).catch((err) => {
    categoriesPromise = null; // allow a retry after a failure
    throw err;
  });
  return categoriesPromise;
}

/* =========================
   ITEMS
========================= */

export function getItems(filters: FilterParams = {}, offset = 0): Promise<Item[]> {
  const params = new URLSearchParams();
  if (filters.category) params.set("category", filters.category);
  if (filters.days) params.set("days", String(filters.days));
  if (filters.location) params.set("location", filters.location);
  if (filters.search) params.set("search", filters.search);
  params.set("limit", String(PAGE_SIZE));
  if (offset) params.set("offset", String(offset));
  return request<Item[]>(`/api/items?${params.toString()}`);
}

export function getMyItems(includeArchived = false): Promise<MyItem[]> {
  const query = includeArchived ? "?include_archived=true" : "";
  return request<MyItem[]>("/api/items/mine" + query);
}

export function addItem(formData: FormData): Promise<Item> {
  return request<Item>("/api/items", { method: "POST", body: formData });
}

/** Owner-only. The API archives the listing (soft delete) and refuses while a claim is active. */
export function deleteItem(itemId: number): Promise<{ item_id: number; status: "ARCHIVED" }> {
  return request(`/api/items/${itemId}`, { method: "DELETE" });
}

/* =========================
   CLAIMS
========================= */

export function claimItem(data: {
  item_id: number;
  id_number: string;
  room_number: string;
  phone_number: string;
}): Promise<{ claim_id: number; expires_at: string | null }> {
  return request("/api/claims", { method: "POST", body: data });
}

export function getRecentClaims(): Promise<PublicClaim[]> {
  return request<PublicClaim[]>("/api/claims");
}

export function getMyClaims(): Promise<MyClaim[]> {
  return request<MyClaim[]>("/api/claims/my");
}

export function cancelClaim(claimId: number): Promise<unknown> {
  return request(`/api/claims/${claimId}`, { method: "DELETE" });
}

export function completeClaim(claimId: number): Promise<unknown> {
  return request(`/api/claims/${claimId}/complete`, { method: "POST" });
}

export function errorMessage(err: unknown, fallback = "Something went wrong."): string {
  return err instanceof Error && err.message ? err.message : fallback;
}
