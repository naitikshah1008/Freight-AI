import { useEffect, useState } from "react";
import { ACTION, EQUIPMENT, pickupDate, time } from "../format";
import type { AuditEvent, Draft, EmailDetail, LoadDetails } from "../types";
import { CategoryBadge, StatusBadge } from "./Badges";

interface Props {
  email: EmailDetail;
  onApprove: (body: string) => Promise<void>;
  onReject: (reason: string) => Promise<void>;
}

export function EmailView({ email, onApprove, onReject }: Props) {
  const injection = email.error?.includes("prompt injection");

  return (
    <article className="email-view">
      <header className="email-header">
        <div className="badges">
          <StatusBadge status={email.status} />
          <CategoryBadge category={email.category} />
        </div>
        <h1>{email.subject || "(no subject)"}</h1>
        <p className="muted">
          From <strong>{email.from_address}</strong> · to {email.to_address} · {time(email.received_at)}
        </p>
      </header>

      {email.status === "processing" && <div className="banner banner-info">The AI is reading this email…</div>}
      {email.error && email.status !== "processing" && (
        <div className={`banner ${injection ? "banner-danger" : "banner-warn"}`}>
          <strong>{injection ? "Blocked." : "Needs a human."}</strong> {email.error}
        </div>
      )}

      <section className="card">
        <h3>Original email</h3>
        <pre className="email-body">{email.body}</pre>
      </section>

      {email.load && <LoadCard load={email.load} />}
      {email.draft && <DraftPanel key={email.draft.id} draft={email.draft} onApprove={onApprove} onReject={onReject} />}
      <AuditTimeline events={email.audit} />
    </article>
  );
}

function LoadCard({ load }: { load: LoadDetails }) {
  const fields: [string, string | null][] = [
    ["Pickup", load.pickup_date && pickupDate(load.pickup_date)],
    ["Equipment", load.equipment && (EQUIPMENT[load.equipment] ?? load.equipment)],
    ["Weight", load.weight_lbs !== null ? `${load.weight_lbs.toLocaleString()} lbs` : null],
    ["Rate", load.rate_usd !== null ? `$${Number(load.rate_usd).toLocaleString()}` : null],
    ["Reference", load.reference_number],
  ];
  const warnings = load.raw.warnings ?? [];

  return (
    <section className="card">
      <h3>
        Extracted by AI <span className="muted small">· {load.raw.model}</span>
      </h3>
      {load.raw.summary && <p className="summary">{load.raw.summary}</p>}
      <div className="lane">
        <span>{load.origin ?? "Origin ?"}</span>
        <span className="arrow">→</span>
        <span>{load.destination ?? "Destination ?"}</span>
      </div>
      <dl className="fields">
        {fields.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd className={value ? "" : "missing"}>{value ?? "not stated"}</dd>
          </div>
        ))}
      </dl>
      {load.raw.pickup_date_text && (
        <p className="muted small">
          Pickup written as “{load.raw.pickup_date_text}”; the date was worked out by code, not the model.
        </p>
      )}
      {warnings.length > 0 && (
        <ul className="warnings">
          {warnings.map((w) => (
            <li key={w}>⚠ {w}</li>
          ))}
        </ul>
      )}
    </section>
  );
}

function DraftPanel({ draft, onApprove, onReject }: { draft: Draft } & Pick<Props, "onApprove" | "onReject">) {
  const [text, setText] = useState(draft.body);
  const [busy, setBusy] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const pending = draft.status === "pending";
  const edited = text.trim() !== draft.ai_body.trim();

  // A new decision (from this tab or another) replaces whatever is in the editor.
  useEffect(() => setText(draft.body), [draft.status, draft.body]);

  const act = async (fn: () => Promise<void>) => {
    setBusy(true);
    try {
      await fn();
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="card draft">
      <h3>
        {pending ? "AI draft reply" : "Reply"}
        {edited && <span className="badge badge-outline">Edited by you</span>}
      </h3>
      {pending ? (
        <textarea value={text} onChange={(e) => setText(e.target.value)} rows={8} disabled={busy} />
      ) : (
        <pre className="email-body">{draft.body}</pre>
      )}

      {pending && rejecting ? (
        <div className="actions">
          <input
            className="reason"
            placeholder="Reason (optional), e.g. customer booked elsewhere"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            autoFocus
          />
          <button className="btn btn-secondary" disabled={busy} onClick={() => setRejecting(false)}>
            Cancel
          </button>
          <button className="btn btn-danger" disabled={busy} onClick={() => act(() => onReject(reason))}>
            Reject reply
          </button>
        </div>
      ) : pending ? (
        <div className="actions">
          <span className="muted small">Nothing is sent until you approve.</span>
          <button className="btn btn-secondary" disabled={busy} onClick={() => setRejecting(true)}>
            Reject
          </button>
          <button className="btn btn-primary" disabled={busy || !text.trim()} onClick={() => act(() => onApprove(text))}>
            {busy ? "Working…" : "Approve & send"}
          </button>
        </div>
      ) : (
        <p className="muted small">
          {draft.status === "rejected" && `Rejected by ${draft.decided_by}.`}
          {draft.status === "approved" && `Approved by ${draft.decided_by}, sending…`}
          {draft.status === "sent" && `Approved by ${draft.decided_by}, sent at ${time(draft.sent_at!)}.`}
        </p>
      )}
    </section>
  );
}

function AuditTimeline({ events }: { events: AuditEvent[] }) {
  return (
    <section className="card">
      <h3>Audit trail</h3>
      <ol className="timeline">
        {events.map((e, i) => (
          <li key={i}>
            <span className={`dot actor-${e.actor === "ai" ? "ai" : e.actor === "system" || e.actor === "webhook" ? "system" : "human"}`} />
            <div>
              <div>
                <strong>{ACTION[e.action] ?? e.action}</strong> <span className="muted">by {e.actor}</span>
              </div>
              <div className="muted small">
                {time(e.created_at)}
                {detailText(e) && ` · ${detailText(e)}`}
              </div>
            </div>
          </li>
        ))}
      </ol>
    </section>
  );
}

function detailText({ action, details }: AuditEvent): string {
  switch (action) {
    case "email.analyzed":
      return `${details.category}${details.injection ? ", flagged as prompt injection" : ""}`;
    case "draft.approved":
      return details.edited ? "edited before sending" : "sent as the AI wrote it";
    case "draft.rejected":
      return (details.reason as string) || "";
    case "email.sent":
      return `to ${details.to}`;
    case "email.needs_review":
      return String(details.reason ?? "");
    default:
      return "";
  }
}
