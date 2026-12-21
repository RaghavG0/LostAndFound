import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen } from "@testing-library/react";
import { storeSession } from "@/lib/auth";

const { replace, getItemsMock, getMyItemsMock } = vi.hoisted(() => ({
  replace: vi.fn(),
  getItemsMock: vi.fn(),
  getMyItemsMock: vi.fn(),
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace }),
  usePathname: () => "/items",
}));
vi.mock("@/hooks/use-toast", () => ({ useToast: () => ({ toast: vi.fn() }), toast: vi.fn() }));

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual,
    getItems: (...a: unknown[]) => getItemsMock(...a),
    getMyItems: (...a: unknown[]) => getMyItemsMock(...a),
    getCategories: () => Promise.resolve([{ category_id: 1, category_name: "Electronics" }]),
  };
});

import ItemsPage from "@/app/items/page";
import MyReportsPage from "@/app/my-reports/page";
import { ApiError } from "@/lib/api";

beforeEach(() => {
  replace.mockReset();
  getItemsMock.mockReset();
  getMyItemsMock.mockReset();
});

function signIn() {
  storeSession({
    token: "t",
    expires_at: Math.floor(Date.now() / 1000) + 3600,
    user: { user_id: 1, email: "a@hyderabad.bits-pilani.ac.in", name: "A", is_admin: false },
  });
}

describe("Items page", () => {
  it("redirects to sign-in without a session", async () => {
    render(<ItemsPage />);
    await vi.waitFor(() => expect(replace).toHaveBeenCalledWith("/"));
    expect(getItemsMock).not.toHaveBeenCalled();
  });

  it("shows a loading state, then the empty state", async () => {
    signIn();
    let resolve!: (v: unknown[]) => void;
    getItemsMock.mockReturnValue(new Promise((r) => (resolve = r)));
    render(<ItemsPage />);
    expect(await screen.findByTestId("items-loading")).toBeInTheDocument();
    resolve([]);
    expect(await screen.findByText("No items found")).toBeInTheDocument();
  });

  it("shows the API error with a retry button instead of a blank page", async () => {
    signIn();
    getItemsMock.mockRejectedValue(new ApiError("Database temporarily unavailable, please try again", 503));
    render(<ItemsPage />);
    expect(await screen.findByText("Database temporarily unavailable, please try again")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /try again/i })).toBeInTheDocument();
  });
});

describe("My Reports page", () => {
  it("disables delete while a claim is active and shows the masked ID", async () => {
    signIn();
    getMyItemsMock.mockResolvedValue([
      {
        item_id: 3, item_name: "Watch", description: null, location_found: "Gym", date_found: "2026-12-01",
        image_url: null, thumbnail_url: null, category_id: 3, category_name: "Wearables", status: "CLAIMED",
        created_at: "2026-12-01T00:00:00Z", reporter_name: "A", reporter_phone: "1", reporter_room: "R",
        is_owner: true, archived_at: null,
        claim: {
          claim_id: 9, claim_status: "ACTIVE", claimant_name: "Chetan", claimant_email: "c@x", claimant_phone: "900",
          claimant_room: "BM-2", claimant_id_number_masked: "•••••002H", claimed_at: "2026-12-02T00:00:00Z",
          expires_at: "2026-12-09T00:00:00Z",
        },
      },
    ]);
    render(<MyReportsPage />);
    expect(await screen.findByText(/claimed by chetan/i)).toBeInTheDocument();
    expect(screen.getByText("•••••002H")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /delete listing watch/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /confirm handover/i })).toBeEnabled();
  });

  it("shows an empty state", async () => {
    signIn();
    getMyItemsMock.mockResolvedValue([]);
    render(<MyReportsPage />);
    expect(await screen.findByText(/haven't reported any items/i)).toBeInTheDocument();
  });
});
