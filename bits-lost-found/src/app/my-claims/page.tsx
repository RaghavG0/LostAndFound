"use client";

import { useCallback, useEffect, useState } from "react";
import { cancelClaim, errorMessage, getMyClaims, resolveImageUrl, type MyClaim } from "@/lib/api";
import { useRequireAuth } from "@/lib/auth";
import { formatDate, formatDateTime } from "@/lib/format";
import Navbar from "@/components/Navbar";
import StatusBadge from "@/components/StatusBadge";
import { useToast } from "@/hooks/use-toast";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { AlertTriangle, Calendar, Hash, Inbox, Loader2, MapPin, Phone, Trash2 } from "lucide-react";

export default function MyClaimsPage() {
  const session = useRequireAuth();
  const { toast } = useToast();
  const [claims, setClaims] = useState<MyClaim[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedImage, setSelectedImage] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<MyClaim | null>(null);
  const [cancelling, setCancelling] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setClaims(await getMyClaims());
    } catch (err) {
      setError(errorMessage(err, "Failed to load your claims."));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (session) load();
  }, [session, load]);

  const handleCancel = async (e: React.MouseEvent) => {
    e.preventDefault();
    if (!confirming || cancelling) return;
    setCancelling(true);
    try {
      await cancelClaim(confirming.claim_id);
      toast({ title: "Claim cancelled", description: "The item is available to others again." });
      setClaims((prev) =>
        prev.map((c) => (c.claim_id === confirming.claim_id ? { ...c, claim_status: "CANCELLED", reporter_phone: null, reporter_room: null, reporter_email: null } : c)),
      );
    } catch (err) {
      toast({ title: "Couldn't cancel claim", description: errorMessage(err), variant: "destructive" });
      load();
    } finally {
      setCancelling(false);
      setConfirming(null);
    }
  };

  if (!session) return null;

  return (
    <div className="min-h-screen bg-background">
      <Navbar />

      <div className="page-container">
        <h1 className="text-3xl font-bold font-display mb-2">My Claims</h1>
        <p className="text-muted-foreground text-sm mb-6">
          Collect active claims from the finder before the pickup deadline, or the item is released.
        </p>

        {loading ? (
          <div className="space-y-4" data-testid="claims-loading">
            {[1, 2].map((i) => (
              <div key={i} className="glass-card rounded-xl p-5 h-24 animate-pulse-warm" />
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
        ) : claims.length === 0 ? (
          <div className="text-center py-20">
            <Inbox className="mx-auto mb-4 w-10 h-10 text-muted-foreground" />
            <p>No claims yet.</p>
          </div>
        ) : (
          <div className="space-y-4">
            {claims.map((claim) => (
              <div key={claim.claim_id} className="glass-card rounded-xl p-5 flex flex-col sm:flex-row sm:justify-between sm:items-center gap-4">
                <div className="space-y-1">
                  <p
                    className="font-semibold flex items-center gap-2 cursor-pointer"
                    onClick={() => setSelectedImage(resolveImageUrl(claim.image_url))}
                  >
                    <Hash className="w-4 h-4" />
                    {claim.claim_id} — {claim.item_name}
                    <StatusBadge status={claim.claim_status} />
                  </p>
                  <p className="text-sm text-muted-foreground flex items-center gap-2">
                    <Calendar className="w-4 h-4" />
                    Claimed {formatDate(claim.claimed_at)}
                    {claim.claim_status === "ACTIVE" && claim.expires_at && <> · collect by {formatDateTime(claim.expires_at)}</>}
                  </p>
                  {claim.claim_status === "ACTIVE" && (
                    <p className="text-sm flex flex-wrap items-center gap-x-4 gap-y-1">
                      <span className="flex items-center gap-1">
                        <MapPin className="w-4 h-4 text-primary/70" />
                        Pick up from {claim.reporter_name}
                        {claim.reporter_room ? `, room ${claim.reporter_room}` : ""}
                      </span>
                      {(claim.reporter_phone || claim.reporter_email) && (
                        <span className="flex items-center gap-1">
                          <Phone className="w-4 h-4 text-primary/70" />
                          {claim.reporter_phone ?? claim.reporter_email}
                        </span>
                      )}
                    </p>
                  )}
                  <p className="text-xs text-muted-foreground">
                    Your details: room {claim.room_number} · phone {claim.phone_number}
                    {claim.id_number ? ` · ID ${claim.id_number}` : ""}
                  </p>
                </div>

                {claim.claim_status === "ACTIVE" && (
                  <button
                    onClick={() => setConfirming(claim)}
                    className="bg-red-500 text-white px-4 py-2 rounded-xl flex items-center gap-2 self-start sm:self-auto"
                  >
                    <Trash2 className="w-4 h-4" />
                    Cancel claim
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      <AlertDialog open={confirming !== null} onOpenChange={(open) => !open && !cancelling && setConfirming(null)}>
        <AlertDialogContent className="rounded-2xl">
          <AlertDialogHeader>
            <AlertDialogTitle>Cancel your claim on &ldquo;{confirming?.item_name}&rdquo;?</AlertDialogTitle>
            <AlertDialogDescription>
              The item goes back on the public list and someone else can claim it.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter className="gap-2">
            <AlertDialogCancel disabled={cancelling} className="rounded-xl">
              Keep claim
            </AlertDialogCancel>
            <AlertDialogAction
              onClick={handleCancel}
              disabled={cancelling}
              className="rounded-xl bg-destructive text-destructive-foreground hover:bg-destructive/90"
            >
              {cancelling ? (
                <>
                  <Loader2 className="w-4 h-4 mr-2 animate-spin" /> Cancelling…
                </>
              ) : (
                "Cancel claim"
              )}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {selectedImage && (
        <div className="fixed inset-0 bg-black/70 flex items-center justify-center z-50" onClick={() => setSelectedImage(null)}>
          <div className="bg-white rounded-2xl p-4 relative max-w-lg w-full mx-4">
            <button onClick={() => setSelectedImage(null)} className="absolute top-3 right-4 text-lg font-bold" aria-label="Close">
              ✕
            </button>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={selectedImage} className="w-full rounded-xl" alt="Claimed item" />
          </div>
        </div>
      )}
    </div>
  );
}
