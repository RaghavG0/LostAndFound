"use client";

import { useState } from "react";
import { type Item, ApiError, claimItem, errorMessage, resolveImageUrl } from "@/lib/api";
import { formatDate } from "@/lib/format";
import { useToast } from "@/hooks/use-toast";
import DeleteItemButton from "@/components/DeleteItemButton";
import { MapPin, Calendar, Tag, ArrowRight, UserCheck } from "lucide-react";

interface ItemCardProps {
  item: Item;
  /** Item left the public list (claimed, deleted, or found to be gone). */
  onRemoved?: (itemId: number) => void;
  /** Reload the list, e.g. after a conflict. */
  onRefresh?: () => void;
}

const EMPTY_CLAIM = { id_number: "", room_number: "", phone_number: "" };

const ItemCard = ({ item, onRemoved, onRefresh }: ItemCardProps) => {
  const { toast } = useToast();
  const [showModal, setShowModal] = useState(false);
  const [preview, setPreview] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [claimForm, setClaimForm] = useState(EMPTY_CLAIM);

  const thumb = resolveImageUrl(item.thumbnail_url ?? item.image_url);
  const full = resolveImageUrl(item.image_url);

  const handleClaimSubmit = async () => {
    if (submitting) return;
    if (!claimForm.id_number || !claimForm.room_number || !claimForm.phone_number) {
      toast({ title: "Missing fields", description: "Please fill all claim details.", variant: "destructive" });
      return;
    }
    try {
      setSubmitting(true);
      await claimItem({ item_id: item.item_id, ...claimForm });
      toast({
        title: "Claim successful 🎉",
        description: "Collect it from the finder within 7 days. Pickup details are in My Claims.",
      });
      setShowModal(false);
      setClaimForm(EMPTY_CLAIM);
      onRemoved?.(item.item_id);
    } catch (err) {
      toast({ title: "Claim failed", description: errorMessage(err, "Failed to claim item."), variant: "destructive" });
      // 404/409: someone else got there first or the listing was removed. Resync.
      if (err instanceof ApiError && (err.status === 404 || err.status === 409)) {
        setShowModal(false);
        onRefresh?.();
      }
    } finally {
      setSubmitting(false);
    }
  };

  const hasContact = item.reporter_room || item.reporter_phone;

  return (
    <>
      <div className="group glass-card rounded-2xl overflow-hidden transition-all duration-300 hover:shadow-card-hover hover:-translate-y-1">
        <div className="aspect-[4/3] bg-muted overflow-hidden relative">
          {/* eslint-disable-next-line @next/next/no-img-element -- CDN already resizes (see docs/image_storage.md) */}
          <img
            src={thumb ?? "/placeholder.svg"}
            alt={item.item_name}
            loading="lazy"
            decoding="async"
            width={640}
            height={480}
            className="w-full h-full object-cover cursor-pointer"
            onClick={() => full && setPreview(true)}
            onError={(e) => {
              (e.target as HTMLImageElement).src = "/placeholder.svg";
            }}
          />
          <div className="absolute top-3 left-3 flex gap-2">
            <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-medium bg-card/90 backdrop-blur-sm text-foreground border border-border">
              <Tag className="w-3 h-3 text-primary" />
              {item.category_name || "Unknown"}
            </span>
            {item.is_owner && (
              <span className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-medium bg-primary text-primary-foreground">
                <UserCheck className="w-3 h-3" />
                Your listing
              </span>
            )}
          </div>
        </div>

        <div className="p-5">
          <h3 className="font-display font-bold text-foreground mb-1.5 line-clamp-1 text-lg">{item.item_name}</h3>
          {item.description && (
            <p className="text-sm text-muted-foreground mb-4 line-clamp-2 leading-relaxed">{item.description}</p>
          )}

          <div className="flex items-center gap-4 text-xs text-muted-foreground mb-4">
            <span className="flex items-center gap-1.5">
              <MapPin className="w-3.5 h-3.5 text-primary/70" />
              {item.location_found}
            </span>
            <span className="flex items-center gap-1.5">
              <Calendar className="w-3.5 h-3.5 text-primary/70" />
              {formatDate(item.date_found)}
            </span>
          </div>

          <div className="text-xs text-muted-foreground mb-5 border-t pt-3">
            <p>
              <strong>Reported by:</strong> {item.reporter_name}
            </p>
            {hasContact ? (
              <>
                <p>
                  <strong>Pickup Room:</strong> {item.reporter_room ?? "—"}
                </p>
                <p>
                  <strong>Phone:</strong> {item.reporter_phone ?? "—"}
                </p>
              </>
            ) : (
              item.reporter_email && (
                <p>
                  <strong>Contact:</strong> {item.reporter_email}
                </p>
              )
            )}
          </div>

          {item.is_owner ? (
            <DeleteItemButton
              itemId={item.item_id}
              itemName={item.item_name}
              onDeleted={(id) => onRemoved?.(id)}
              className="w-full"
            />
          ) : (
            <button
              onClick={() => setShowModal(true)}
              className="w-full btn-primary flex items-center justify-center gap-2 group/btn"
            >
              Claim This Item
              <ArrowRight className="w-4 h-4 transition-transform group-hover/btn:translate-x-0.5" />
            </button>
          )}
        </div>
      </div>

      {showModal && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Claim item"
          className="fixed inset-0 bg-black/70 backdrop-blur-sm flex items-center justify-center z-[100] px-4"
        >
          <div className="bg-white dark:bg-zinc-900 rounded-2xl p-6 w-full max-w-[400px] space-y-4 shadow-2xl border border-border">
            <h2 className="font-bold text-lg">Claim {item.item_name}</h2>
            <p className="text-xs text-muted-foreground">
              Your ID number is only shared with you, the finder (last 4 characters) and administrators.
            </p>
            <input
              placeholder="ID Number"
              className="input-styled"
              value={claimForm.id_number}
              maxLength={50}
              onChange={(e) => setClaimForm({ ...claimForm, id_number: e.target.value })}
            />
            <input
              placeholder="Room Number"
              className="input-styled"
              value={claimForm.room_number}
              maxLength={50}
              onChange={(e) => setClaimForm({ ...claimForm, room_number: e.target.value })}
            />
            <input
              placeholder="Phone Number"
              className="input-styled"
              inputMode="tel"
              value={claimForm.phone_number}
              maxLength={20}
              onChange={(e) => setClaimForm({ ...claimForm, phone_number: e.target.value })}
            />
            <div className="flex gap-2 pt-2">
              <button className="w-full btn-primary" onClick={handleClaimSubmit} disabled={submitting}>
                {submitting ? "Submitting..." : "Submit Claim"}
              </button>
              <button className="w-full bg-muted rounded-xl" onClick={() => setShowModal(false)} disabled={submitting}>
                Cancel
              </button>
            </div>
          </div>
        </div>
      )}

      {preview && full && (
        <div className="fixed inset-0 bg-black/80 flex items-center justify-center z-50" onClick={() => setPreview(false)}>
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={full} alt={item.item_name} className="max-h-[90vh] max-w-[90vw] rounded-xl" />
        </div>
      )}
    </>
  );
};

export default ItemCard;
