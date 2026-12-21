"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { completeClaim, errorMessage, getMyItems, resolveImageUrl, type MyItem } from "@/lib/api";
import { useRequireAuth } from "@/lib/auth";
import { formatDate, formatDateTime } from "@/lib/format";
import Navbar from "@/components/Navbar";
import StatusBadge from "@/components/StatusBadge";
import DeleteItemButton from "@/components/DeleteItemButton";
import { useToast } from "@/hooks/use-toast";
import { AlertTriangle, CheckCircle2, FileText, Inbox, Loader2 } from "lucide-react";

/** Items the signed-in user reported: status, the live claim (for handover), delete. */
export default function MyReportsPage() {
  const session = useRequireAuth();
  const { toast } = useToast();
  const [items, setItems] = useState<MyItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [showArchived, setShowArchived] = useState(false);
  const [completing, setCompleting] = useState<number | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setItems(await getMyItems(showArchived));
    } catch (err) {
      setError(errorMessage(err, "Failed to load your reports."));
    } finally {
      setLoading(false);
    }
  }, [showArchived]);

  useEffect(() => {
    if (session) load();
  }, [session, load]);

  const onDeleted = (itemId: number) => {
    if (showArchived) load();
    else setItems((prev) => prev.filter((i) => i.item_id !== itemId));
  };

  const confirmHandover = async (item: MyItem) => {
    if (!item.claim || completing) return;
    setCompleting(item.claim.claim_id);
    try {
      await completeClaim(item.claim.claim_id);
      toast({ title: "Handover confirmed", description: `"${item.item_name}" is marked as returned.` });
      await load();
    } catch (err) {
      toast({ title: "Couldn't confirm handover", description: errorMessage(err), variant: "destructive" });
      load();
    } finally {
      setCompleting(null);
    }
  };

  if (!session) return null;

  return (
    <div className="min-h-screen bg-background">
      <Navbar />
      <div className="page-container">
        <div className="mb-6 flex flex-col sm:flex-row sm:items-end sm:justify-between gap-3">
          <div>
            <h1 className="text-3xl font-bold font-display flex items-center gap-3 mb-2">
              <div className="w-10 h-10 rounded-xl gradient-warm flex items-center justify-center shadow-warm">
                <FileText className="w-5 h-5 text-primary-foreground" />
              </div>
              My Reports
            </h1>
            <p className="text-muted-foreground text-sm ml-[52px]">Items you reported, who claimed them, and handovers.</p>
          </div>
          <label className="text-sm flex items-center gap-2 text-muted-foreground">
            <input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)} />
            Show deleted listings
          </label>
        </div>

        {loading ? (
          <div className="space-y-4" data-testid="reports-loading">
            {[1, 2].map((i) => (
              <div key={i} className="glass-card rounded-xl p-5 h-28 animate-pulse-warm" />
            ))}
          </div>
        ) : error ? (
          <div className="text-center py-20">
            <AlertTriangle className="w-10 h-10 mx-auto mb-4 text-destructive/70" />
            <p className="text-muted-foreground text-sm mb-5">{error}</p>
            <button onClick={load} className="btn-secondary">
              Try again
            </button>
          </div>
        ) : items.length === 0 ? (
          <div className="text-center py-20">
            <Inbox className="mx-auto mb-4 w-10 h-10 text-muted-foreground" />
            <p className="mb-4">You haven&apos;t reported any items.</p>
            <Link href="/add-item" className="btn-primary">
              Report a found item
            </Link>
          </div>
        ) : (
          <div className="space-y-4">
            {items.map((item) => {
              const thumb = resolveImageUrl(item.thumbnail_url ?? item.image_url);
              const activeClaim = item.claim?.claim_status === "ACTIVE" ? item.claim : null;
              return (
                <div key={item.item_id} className="glass-card rounded-xl p-5 flex flex-col md:flex-row gap-5">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src={thumb ?? "/placeholder.svg"}
                    alt={item.item_name}
                    loading="lazy"
                    className="w-full md:w-40 h-32 object-cover rounded-lg bg-muted"
                  />
                  <div className="flex-1 space-y-2">
                    <p className="font-semibold flex items-center gap-2 flex-wrap">
                      {item.item_name} <StatusBadge status={item.status} />
                    </p>
                    <p className="text-sm text-muted-foreground">
                      {item.category_name} · found {formatDate(item.date_found)} at {item.location_found}
                    </p>
                    {activeClaim && (
                      <div className="text-sm rounded-lg border border-border p-3 bg-muted/30">
                        <p className="font-medium mb-1">Claimed by {activeClaim.claimant_name}</p>
                        <p className="text-muted-foreground">
                          {activeClaim.claimant_phone} · room {activeClaim.claimant_room} · {activeClaim.claimant_email}
                        </p>
                        <p className="text-muted-foreground">
                          ID ends in <span className="font-mono">{activeClaim.claimant_id_number_masked ?? "—"}</span>
                          {activeClaim.expires_at && <> · pickup deadline {formatDateTime(activeClaim.expires_at)}</>}
                        </p>
                      </div>
                    )}
                    {item.status === "RETURNED" && item.claim && (
                      <p className="text-sm text-muted-foreground">Returned to {item.claim.claimant_name}.</p>
                    )}
                  </div>
                  {item.status !== "ARCHIVED" && (
                    <div className="flex md:flex-col gap-2 md:w-48">
                      {activeClaim && (
                        <button
                          onClick={() => confirmHandover(item)}
                          disabled={completing !== null}
                          className="btn-primary flex items-center justify-center gap-2"
                        >
                          {completing === activeClaim.claim_id ? (
                            <Loader2 className="w-4 h-4 animate-spin" />
                          ) : (
                            <CheckCircle2 className="w-4 h-4" />
                          )}
                          Confirm handover
                        </button>
                      )}
                      <DeleteItemButton
                        itemId={item.item_id}
                        itemName={item.item_name}
                        onDeleted={onDeleted}
                        disabled={item.status === "CLAIMED"}
                        disabledReason="This item has an active claim. Confirm the handover or wait for the claim to be cancelled or expire."
                      />
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}
