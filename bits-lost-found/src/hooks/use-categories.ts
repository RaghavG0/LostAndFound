"use client";

import { useEffect, useState } from "react";
import { getCategories, type Category } from "@/lib/api";

export function useCategories() {
  const [categories, setCategories] = useState<Category[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    getCategories()
      .then((c) => active && setCategories(c))
      .catch(() => active && setError("Could not load categories"));
    return () => {
      active = false;
    };
  }, []);

  return { categories, error, loading: !error && categories.length === 0 };
}
