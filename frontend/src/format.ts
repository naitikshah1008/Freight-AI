import type { Category, EmailStatus } from "./types";

export const STATUS: Record<EmailStatus, { label: string; tone: string }> = {
  received: { label: "Received", tone: "neutral" },
  processing: { label: "AI working…", tone: "info" },
  awaiting_approval: { label: "Needs approval", tone: "accent" },
  needs_review: { label: "Needs review", tone: "warn" },
  approved: { label: "Sending…", tone: "info" },
  sent: { label: "Sent", tone: "ok" },
  rejected: { label: "Rejected", tone: "neutral" },
  failed: { label: "Failed", tone: "danger" },
};

export const CATEGORY: Record<Category, string> = {
  load_tender: "Load tender",
  rate_request: "Rate request",
  status_update: "Status update",
  invoice: "Invoice",
  other: "Other",
};

export const EQUIPMENT: Record<string, string> = {
  dry_van: "Dry van",
  reefer: "Reefer",
  flatbed: "Flatbed",
  other: "Other",
};

export const ACTION: Record<string, string> = {
  "email.received": "Email received",
  "email.analyzed": "AI analyzed the email",
  "draft.created": "AI drafted a reply",
  "email.needs_review": "Sent to human review",
  "draft.approved": "Reply approved",
  "draft.rejected": "Reply rejected",
  "email.sent": "Reply sent",
  "email.failed": "Processing failed",
};

export function time(iso: string): string {
  return new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit", second: "2-digit" });
}

export function shortDate(iso: string): string {
  const d = new Date(iso);
  const today = new Date().toDateString() === d.toDateString();
  return today ? d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : d.toLocaleDateString([], { month: "short", day: "numeric" });
}

export function pickupDate(isoDate: string): string {
  // A plain date ("2026-12-21"): format it without shifting it through a timezone.
  const [y, m, d] = isoDate.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
}
