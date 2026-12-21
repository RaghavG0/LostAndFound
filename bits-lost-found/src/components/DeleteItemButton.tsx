"use client";

import { useState } from "react";
import { Loader2, Trash2 } from "lucide-react";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { deleteItem, errorMessage } from "@/lib/api";
import { useToast } from "@/hooks/use-toast";

interface DeleteItemButtonProps {
  itemId: number;
  itemName: string;
  onDeleted: (itemId: number) => void;
  disabled?: boolean;
  disabledReason?: string;
  className?: string;
}

/**
 * Rendered only for the item's reporter (the API reports `is_owner`). The API enforces
 * ownership again, so hiding the button is a UX choice, not the security boundary.
 */
export default function DeleteItemButton({
  itemId,
  itemName,
  onDeleted,
  disabled,
  disabledReason,
  className = "",
}: DeleteItemButtonProps) {
  const { toast } = useToast();
  const [open, setOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const handleConfirm = async (e: React.MouseEvent) => {
    e.preventDefault(); // keep the dialog open while the request runs
    if (deleting) return; // ignore repeated clicks
    setDeleting(true);
    try {
      await deleteItem(itemId);
      toast({ title: "Listing deleted", description: `"${itemName}" no longer appears in found items.` });
      setOpen(false);
      onDeleted(itemId);
    } catch (err) {
      toast({ title: "Couldn't delete listing", description: errorMessage(err), variant: "destructive" });
      setOpen(false);
    } finally {
      setDeleting(false);
    }
  };

  return (
    <AlertDialog open={open} onOpenChange={(next) => !deleting && setOpen(next)}>
      <AlertDialogTrigger asChild>
        <button
          type="button"
          disabled={disabled || deleting}
          title={disabled ? disabledReason : undefined}
          aria-label={`Delete listing ${itemName}`}
          className={`flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl text-sm font-medium border border-destructive/30 text-destructive hover:bg-destructive/10 transition-all duration-200 disabled:opacity-50 disabled:cursor-not-allowed ${className}`}
        >
          <Trash2 className="w-4 h-4" />
          Delete listing
        </button>
      </AlertDialogTrigger>
      <AlertDialogContent className="rounded-2xl">
        <AlertDialogHeader>
          <AlertDialogTitle>Delete &ldquo;{itemName}&rdquo;?</AlertDialogTitle>
          <AlertDialogDescription>
            Deleting removes this item from the public found-items listings, and nobody will be able to claim it.
            Past claim records are kept for the record. This can&apos;t be undone from the app.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter className="gap-2">
          <AlertDialogCancel disabled={deleting} className="rounded-xl">
            Keep listing
          </AlertDialogCancel>
          <AlertDialogAction
            onClick={handleConfirm}
            disabled={deleting}
            aria-busy={deleting}
            className="rounded-xl bg-destructive text-destructive-foreground hover:bg-destructive/90"
          >
            {deleting ? (
              <>
                <Loader2 className="w-4 h-4 mr-2 animate-spin" /> Deleting…
              </>
            ) : (
              "Delete listing"
            )}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
