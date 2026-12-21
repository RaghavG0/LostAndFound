const STYLES: Record<string, string> = {
  FOUND: "bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-200",
  ACTIVE: "bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200",
  CLAIMED: "bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-200",
  RETURNED: "bg-sky-100 text-sky-800 dark:bg-sky-900/40 dark:text-sky-200",
  COMPLETED: "bg-sky-100 text-sky-800 dark:bg-sky-900/40 dark:text-sky-200",
  CANCELLED: "bg-muted text-muted-foreground",
  EXPIRED: "bg-muted text-muted-foreground",
  ARCHIVED: "bg-muted text-muted-foreground",
};

const LABELS: Record<string, string> = {
  FOUND: "Listed",
  ACTIVE: "Awaiting pickup",
  CLAIMED: "Claimed",
  RETURNED: "Returned",
  COMPLETED: "Collected",
  CANCELLED: "Cancelled",
  EXPIRED: "Expired",
  ARCHIVED: "Deleted",
};

export default function StatusBadge({ status }: { status: string }) {
  return (
    <span className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium ${STYLES[status] ?? STYLES.ARCHIVED}`}>
      {LABELS[status] ?? status}
    </span>
  );
}
