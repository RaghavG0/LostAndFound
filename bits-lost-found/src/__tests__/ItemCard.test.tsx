import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { Item } from "@/lib/api";

const { toastMock, deleteItemMock, claimItemMock } = vi.hoisted(() => ({
  toastMock: vi.fn(),
  deleteItemMock: vi.fn(),
  claimItemMock: vi.fn(),
}));
vi.mock("@/hooks/use-toast", () => ({ useToast: () => ({ toast: toastMock }), toast: toastMock }));

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, deleteItem: (...a: unknown[]) => deleteItemMock(...a), claimItem: (...a: unknown[]) => claimItemMock(...a) };
});

import ItemCard from "@/components/ItemCard";
import { ApiError } from "@/lib/api";

const base: Item = {
  item_id: 7,
  item_name: "Blue bottle",
  description: "Milton",
  location_found: "Library",
  date_found: "2026-12-01",
  image_url: null,
  thumbnail_url: null,
  category_id: 1,
  category_name: "Electronics",
  status: "FOUND",
  created_at: "2026-12-01T10:00:00Z",
  reporter_name: "Riya",
  reporter_phone: "9876543210",
  reporter_room: "VK-101",
  is_owner: false,
};

function deferred<T>() {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

beforeEach(() => {
  toastMock.mockReset();
  deleteItemMock.mockReset();
  claimItemMock.mockReset();
});

describe("ItemCard ownership visibility", () => {
  it("shows Claim and no Delete to other users", () => {
    render(<ItemCard item={base} />);
    expect(screen.getByRole("button", { name: /claim this item/i })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /delete listing/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/your listing/i)).not.toBeInTheDocument();
  });

  it("shows Delete and no Claim to the reporter", () => {
    render(<ItemCard item={{ ...base, is_owner: true }} />);
    expect(screen.getByRole("button", { name: /delete listing/i })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /claim this item/i })).not.toBeInTheDocument();
    expect(screen.getByText(/your listing/i)).toBeInTheDocument();
  });

  it("falls back to the reporter email when legacy contact details are unknown", () => {
    render(<ItemCard item={{ ...base, reporter_phone: null, reporter_room: null, reporter_email: "f1@hyderabad.bits-pilani.ac.in" }} />);
    expect(screen.getByText("f1@hyderabad.bits-pilani.ac.in")).toBeInTheDocument();
  });
});

describe("ItemCard delete flow", () => {
  it("asks for confirmation, shows loading, blocks repeat clicks and removes the item", async () => {
    const user = userEvent.setup();
    const onRemoved = vi.fn();
    const pending = deferred<unknown>();
    deleteItemMock.mockReturnValue(pending.promise);

    render(<ItemCard item={{ ...base, is_owner: true }} onRemoved={onRemoved} />);
    await user.click(screen.getByRole("button", { name: /delete listing blue bottle/i }));

    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText(/removes this item from the public found-items listings/i)).toBeInTheDocument();
    expect(deleteItemMock).not.toHaveBeenCalled(); // nothing happens before confirming

    const confirm = within(dialog).getByRole("button", { name: /^delete listing$/i });
    await user.click(confirm);
    const busy = await within(dialog).findByRole("button", { name: /deleting…/i });
    expect(busy).toBeDisabled();
    await user.click(busy); // repeated click while pending
    expect(deleteItemMock).toHaveBeenCalledTimes(1);
    expect(deleteItemMock).toHaveBeenCalledWith(7);

    pending.resolve({ item_id: 7, status: "ARCHIVED" });
    await waitFor(() => expect(onRemoved).toHaveBeenCalledWith(7));
    expect(toastMock).toHaveBeenCalledWith(expect.objectContaining({ title: "Listing deleted" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
  });

  it("does nothing when the user keeps the listing", async () => {
    const user = userEvent.setup();
    render(<ItemCard item={{ ...base, is_owner: true }} />);
    await user.click(screen.getByRole("button", { name: /delete listing blue bottle/i }));
    await user.click(await screen.findByRole("button", { name: /keep listing/i }));
    expect(deleteItemMock).not.toHaveBeenCalled();
  });

  it("shows the server's error and keeps the card when deletion fails", async () => {
    const user = userEvent.setup();
    const onRemoved = vi.fn();
    deleteItemMock.mockRejectedValue(new ApiError("This item has an active claim, so it can't be deleted yet.", 409));

    render(<ItemCard item={{ ...base, is_owner: true }} onRemoved={onRemoved} />);
    await user.click(screen.getByRole("button", { name: /delete listing blue bottle/i }));
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: /^delete listing$/i }));

    await waitFor(() =>
      expect(toastMock).toHaveBeenCalledWith(
        expect.objectContaining({ description: expect.stringMatching(/active claim/), variant: "destructive" }),
      ),
    );
    expect(onRemoved).not.toHaveBeenCalled();
    expect(screen.getByText("Blue bottle")).toBeInTheDocument();
  });
});

describe("ItemCard claim errors", () => {
  it("surfaces a 409 message and refreshes the list", async () => {
    const user = userEvent.setup();
    const onRefresh = vi.fn();
    claimItemMock.mockRejectedValue(new ApiError("This item has already been claimed by someone else", 409));
    render(<ItemCard item={base} onRefresh={onRefresh} />);
    await user.click(screen.getByRole("button", { name: /claim this item/i }));
    await user.type(screen.getByPlaceholderText("ID Number"), "2023A7PS0002H");
    await user.type(screen.getByPlaceholderText("Room Number"), "BM-202");
    await user.type(screen.getByPlaceholderText("Phone Number"), "9000000002");
    await user.click(screen.getByRole("button", { name: /submit claim/i }));
    await waitFor(() => expect(onRefresh).toHaveBeenCalled());
    expect(toastMock).toHaveBeenCalledWith(expect.objectContaining({ description: "This item has already been claimed by someone else" }));
    // user_id is no longer sent: identity comes from the session token
    expect(claimItemMock.mock.calls[0][0]).not.toHaveProperty("user_id");
  });
});
