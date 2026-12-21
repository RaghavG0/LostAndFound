"use client";

import { useState, useEffect, useCallback } from "react";
import { getItems, errorMessage, PAGE_SIZE, type Item, type FilterParams } from "@/lib/api";
import { useRequireAuth } from "@/lib/auth";
import Navbar from "@/components/Navbar";
import Filters from "@/components/Filters";
import ItemCard from "@/components/ItemCard";
import { useToast } from "@/hooks/use-toast";
import { Package, Inbox, AlertTriangle } from "lucide-react";

export default function ItemsPage() {
  const session = useRequireAuth();
  const { toast } = useToast();

  const [items, setItems] = useState<Item[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [hasMore, setHasMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [filters, setFilters] = useState<FilterParams>({});

  const fetchItems = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await getItems(filters);
      setItems(data);
      setHasMore(data.length === PAGE_SIZE);
    } catch (err) {
      setError(errorMessage(err, "Failed to load items."));
    } finally {
      setLoading(false);
    }
  }, [filters]);

  useEffect(() => {
    if (session) fetchItems();
  }, [session, fetchItems]);

  const loadMore = async () => {
    setLoadingMore(true);
    try {
      const next = await getItems(filters, items.length);
      setItems((prev) => {
        const seen = new Set(prev.map((i) => i.item_id));
        return [...prev, ...next.filter((i) => !seen.has(i.item_id))];
      });
      setHasMore(next.length === PAGE_SIZE);
    } catch (err) {
      toast({ title: "Error", description: errorMessage(err, "Failed to load more items."), variant: "destructive" });
    } finally {
      setLoadingMore(false);
    }
  };

  // Claimed or deleted items leave the list immediately, without a full reload.
  const removeItem = useCallback((itemId: number) => {
    setItems((prev) => prev.filter((i) => i.item_id !== itemId));
  }, []);

  if (!session) return null;

  return (
    <div className="min-h-screen bg-background">
      <Navbar />

      <div className="page-container">
        <div className="mb-8 animate-fade-in">
          <h1 className="text-3xl font-bold font-display text-foreground flex items-center gap-3 mb-2">
            <div className="w-10 h-10 rounded-xl gradient-warm flex items-center justify-center shadow-warm">
              <Package className="w-5 h-5 text-primary-foreground" />
            </div>
            Found Items
          </h1>
          <p className="text-muted-foreground text-sm ml-[52px]">
            Browse items found around campus. Spot yours? Claim it!
          </p>
        </div>

        <Filters onFilterChange={setFilters} />

        {loading ? (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-5" data-testid="items-loading">
            {[1, 2, 3, 4, 5, 6].map((i) => (
              <div key={i} className="glass-card rounded-2xl overflow-hidden animate-pulse-warm">
                <div className="aspect-[4/3] bg-muted" />
                <div className="p-5 space-y-3">
                  <div className="h-5 bg-muted rounded-lg w-3/4" />
                  <div className="h-4 bg-muted rounded-lg w-full" />
                  <div className="h-4 bg-muted rounded-lg w-1/2" />
                  <div className="h-10 bg-muted rounded-xl w-full mt-4" />
                </div>
              </div>
            ))}
          </div>
        ) : error ? (
          <div className="text-center py-20 animate-fade-in">
            <AlertTriangle className="w-10 h-10 mx-auto mb-4 text-destructive/70" />
            <p className="text-lg font-display font-semibold text-foreground mb-1">Couldn&apos;t load items</p>
            <p className="text-muted-foreground text-sm mb-5">{error}</p>
            <button onClick={fetchItems} className="btn-secondary">
              Try again
            </button>
          </div>
        ) : items.length === 0 ? (
          <div className="text-center py-20 animate-fade-in">
            <div className="w-20 h-20 rounded-3xl bg-muted flex items-center justify-center mx-auto mb-5">
              <Inbox className="w-10 h-10 text-muted-foreground/40" />
            </div>
            <p className="text-lg font-display font-semibold text-foreground mb-1">No items found</p>
            <p className="text-muted-foreground text-sm">Try adjusting your filters or check back later.</p>
          </div>
        ) : (
          <>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-5">
              {items.map((item, index) => (
                <div
                  key={item.item_id}
                  className="animate-slide-up"
                  style={{ animationDelay: `${Math.min(index, 12) * 0.05}s` }}
                >
                  <ItemCard item={item} onRemoved={removeItem} onRefresh={fetchItems} />
                </div>
              ))}
            </div>
            {hasMore && (
              <div className="text-center mt-8">
                <button onClick={loadMore} disabled={loadingMore} className="btn-secondary">
                  {loadingMore ? "Loading..." : "Load more"}
                </button>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}
