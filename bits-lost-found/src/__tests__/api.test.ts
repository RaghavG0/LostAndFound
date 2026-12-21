import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { request, resolveImageUrl, ApiError, deleteItem, claimItem, getItems } from "@/lib/api";
import { storeSession, getSession } from "@/lib/auth";

function mockFetch(status: number, body: unknown) {
  const fn = vi.fn().mockImplementation(async () =>
    new Response(body === undefined ? "" : JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }),
  );
  vi.stubGlobal("fetch", fn);
  return fn;
}

const session = {
  token: "tok-123",
  expires_at: Math.floor(Date.now() / 1000) + 3600,
  user: { user_id: 1, email: "a@hyderabad.bits-pilani.ac.in", name: "A", is_admin: false },
};

beforeEach(() => storeSession(session));
afterEach(() => vi.unstubAllGlobals());

describe("request()", () => {
  it("sends the bearer token and JSON body to the configured API", async () => {
    const fetchMock = mockFetch(201, { claim_id: 5 });
    await claimItem({ item_id: 3, id_number: "X1", room_number: "R", phone_number: "9999999999" });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("https://api.test/api/claims");
    expect(init.method).toBe("POST");
    expect((init.headers as Headers).get("Authorization")).toBe("Bearer tok-123");
    expect(JSON.parse(init.body)).toEqual({ item_id: 3, id_number: "X1", room_number: "R", phone_number: "9999999999" });
  });

  it("uses the frontend routes that exist on the backend", async () => {
    const fetchMock = mockFetch(200, []);
    await deleteItem(9).catch(() => {});
    await getItems({ search: "bottle", days: 7 });
    expect(fetchMock.mock.calls[0][0]).toBe("https://api.test/api/items/9");
    expect(fetchMock.mock.calls[0][1].method).toBe("DELETE");
    expect(fetchMock.mock.calls[1][0]).toBe("https://api.test/api/items?days=7&search=bottle&limit=30");
  });

  it("surfaces the backend's detail message", async () => {
    mockFetch(409, { detail: "This item has already been claimed by someone else" });
    await expect(request("/api/claims", { method: "POST", body: {} })).rejects.toMatchObject({
      message: "This item has already been claimed by someone else",
      status: 409,
    });
  });

  it("turns FastAPI validation errors into a readable message", async () => {
    mockFetch(422, { detail: [{ loc: ["body", "phone_number"], msg: "Value error, Enter a valid phone number" }] });
    await expect(request("/api/claims")).rejects.toThrow("phone number: Value error, Enter a valid phone number");
  });

  it("reports network failures clearly", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    const err = (await request("/api/items").catch((e: unknown) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.message).toMatch(/could not reach the server/i);
  });

  it("clears the session on 401 so the user is sent to sign in", async () => {
    mockFetch(401, { detail: "Session expired, please sign in again" });
    await expect(request("/api/items")).rejects.toThrow(/session expired/i);
    expect(getSession()).toBeNull();
  });

  it("hides generic 5xx bodies behind a friendly message", async () => {
    mockFetch(500, undefined);
    await expect(request("/api/items")).rejects.toThrow(/server had a problem/i);
  });
});

describe("session", () => {
  it("treats an expired stored session as signed out", () => {
    storeSession({ ...session, expires_at: Math.floor(Date.now() / 1000) - 1 });
    expect(getSession()).toBeNull();
  });
});

describe("resolveImageUrl()", () => {
  it("keeps CDN URLs and prefixes legacy /uploads paths with the API origin", () => {
    expect(resolveImageUrl("https://res.cloudinary.com/x/image/upload/a.jpg")).toBe("https://res.cloudinary.com/x/image/upload/a.jpg");
    expect(resolveImageUrl("/uploads/a.jpg")).toBe("https://api.test/uploads/a.jpg");
    expect(resolveImageUrl(null)).toBeNull();
  });
});
