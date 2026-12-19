// Mirrors backend/app/schemas.py.

export type EmailStatus =
  | "received"
  | "processing"
  | "awaiting_approval"
  | "needs_review"
  | "approved"
  | "sent"
  | "rejected"
  | "failed";

export type Category = "load_tender" | "rate_request" | "status_update" | "invoice" | "other";

export interface Tenant {
  id: string;
  name: string;
  slug: string;
}

export interface EmailSummary {
  id: string;
  message_id: string;
  from_address: string;
  subject: string;
  status: EmailStatus;
  category: Category | null;
  error: string | null;
  received_at: string;
}

export interface LoadDetails {
  origin: string | null;
  destination: string | null;
  pickup_date: string | null;
  equipment: string | null;
  weight_lbs: number | null;
  rate_usd: string | null; // Decimal arrives as a string
  reference_number: string | null;
  raw: { summary?: string; warnings?: string[]; pickup_date_text?: string | null; model?: string };
}

export interface Draft {
  id: string;
  body: string;
  ai_body: string;
  status: "pending" | "approved" | "rejected" | "sent";
  decided_by: string | null;
  decided_at: string | null;
  sent_at: string | null;
}

export interface AuditEvent {
  actor: string;
  action: string;
  details: Record<string, unknown>;
  created_at: string;
}

export interface EmailDetail extends EmailSummary {
  to_address: string;
  body: string;
  load: LoadDetails | null;
  draft: Draft | null;
  audit: AuditEvent[];
}
