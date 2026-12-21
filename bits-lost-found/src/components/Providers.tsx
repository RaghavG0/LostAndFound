"use client";

import { Toaster } from "@/components/ui/toaster";

/** Client-only providers. The original layout never mounted a <Toaster/>, so every
 *  toast() call in the app (errors included) was silently invisible. */
export default function Providers({ children }: { children: React.ReactNode }) {
  return (
    <>
      {children}
      <Toaster />
    </>
  );
}
