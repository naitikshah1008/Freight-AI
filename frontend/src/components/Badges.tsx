import { CATEGORY, STATUS } from "../format";
import type { Category, EmailStatus } from "../types";

export function StatusBadge({ status }: { status: EmailStatus }) {
  const { label, tone } = STATUS[status];
  return <span className={`badge badge-${tone}`}>{label}</span>;
}

export function CategoryBadge({ category }: { category: Category | null }) {
  if (!category) return null;
  return <span className="badge badge-outline">{CATEGORY[category]}</span>;
}
