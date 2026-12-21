"use client";

import { useState, useEffect, useCallback } from "react";
import { getRecentClaims, errorMessage, resolveImageUrl, type PublicClaim } from "@/lib/api";
import { useRequireAuth } from "@/lib/auth";
import { formatDate } from "@/lib/format";
import Navbar from "@/components/Navbar";
import StatusBadge from "@/components/StatusBadge";
import { ClipboardList, Calendar, User, Inbox, Hash, AlertTriangle } from "lucide-react";

/**
 * Campus-wide claim activity. Shows who claimed what and when, but no ID numbers, phone
 * numbers or rooms: the API no longer returns them on this endpoint.
 */
export default function ClaimsPage() {
  const session = useRequireAuth();
  const [claims, setClaims] = useState<PublicClaim[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedImage, setSelectedImage] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setClaims(await getRecentClaims());
    } catch (err) {
      setError(errorMessage(err, "Failed to load claims."));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (session) load();
  }, [session, load]);

  if (!session) return null;

  return (
    <div className="min-h-screen bg-background">
      <Navbar />

      <div className="page-container">
        <div className="mb-8 animate-fade-in">
          <h1 className="text-3xl font-bold font-display text-foreground flex items-center gap-3 mb-2">
            <div className="w-10 h-10 rounded-xl gradient-warm flex items-center justify-center shadow-warm">
              <ClipboardList className="w-5 h-5 text-primary-foreground" />
            </div>
            Recent Claims (Last 30 Days)
          </h1>
          <p className="text-muted-foreground text-sm ml-[52px]">
            Items claimed on campus in the past 30 days. Contact details stay private.
          </p>
        </div>

        {loading ? (
          <div className="glass-card rounded-2xl p-8 animate-pulse-warm">
            <div className="space-y-4">
              {[1, 2, 3].map((i) => (
                <div key={i} className="h-12 bg-muted rounded-xl" />
              ))}
            </div>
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
          <div className="text-center py-20 animate-fade-in">
            <div className="w-20 h-20 rounded-3xl bg-muted flex items-center justify-center mx-auto mb-5">
              <Inbox className="w-10 h-10 text-muted-foreground/40" />
            </div>
            <p className="text-lg font-display font-semibold text-foreground mb-1">No claims found</p>
            <p className="text-muted-foreground text-sm">Nothing claimed in the past 30 days.</p>
          </div>
        ) : (
          <div className="glass-card rounded-2xl overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr className="border-b border-border">
                  {["Claim ID", "Item", "Claimed By", "Status", "Claim Date"].map((h) => (
                    <th key={h} className="px-5 py-4 text-xs text-muted-foreground uppercase text-left">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {claims.map((claim) => (
                  <tr key={claim.claim_id} className="border-b border-border/50 hover:bg-muted/30 transition-colors">
                    <td className="px-5 py-4 text-sm font-mono text-primary">
                      <span className="flex items-center gap-1">
                        <Hash className="w-3 h-3" />
                        {claim.claim_id}
                      </span>
                    </td>
                    <td
                      className="px-5 py-4 text-sm font-semibold text-primary cursor-pointer hover:underline"
                      onClick={() => setSelectedImage(resolveImageUrl(claim.image_url))}
                    >
                      {claim.item_name}
                    </td>
                    <td className="px-5 py-4 text-sm text-muted-foreground">
                      <User className="inline w-3.5 h-3.5 mr-1" />
                      {claim.is_mine ? "You" : claim.claimant_name}
                    </td>
                    <td className="px-5 py-4 text-sm">
                      <StatusBadge status={claim.claim_status} />
                    </td>
                    <td className="px-5 py-4 text-sm text-muted-foreground">
                      <Calendar className="inline w-3.5 h-3.5 mr-1" />
                      {formatDate(claim.claimed_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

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
