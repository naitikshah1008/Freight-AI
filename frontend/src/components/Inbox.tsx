import { useState } from "react";
import { shortDate } from "../format";
import { SAMPLES, type Sample } from "../samples";
import type { EmailSummary } from "../types";
import { CategoryBadge, StatusBadge } from "./Badges";

interface Props {
  emails: EmailSummary[] | undefined;
  error: string | undefined;
  selectedId: string | null;
  onSelect: (id: string) => void;
  onSimulate: (sample: Sample) => Promise<void>;
}

export function Inbox({ emails, error, selectedId, onSelect, onSimulate }: Props) {
  const [menuOpen, setMenuOpen] = useState(false);
  const waiting = emails?.filter((e) => e.status === "awaiting_approval").length ?? 0;

  return (
    <aside className="inbox">
      <div className="inbox-head">
        <div>
          <h2>Inbox</h2>
          <span className="muted">{waiting} waiting for approval</span>
        </div>
        <div className="menu">
          <button className="btn btn-secondary" onClick={() => setMenuOpen((o) => !o)}>
            Simulate email ▾
          </button>
          {menuOpen && (
            <ul className="menu-list" onMouseLeave={() => setMenuOpen(false)}>
              {SAMPLES.map((s) => (
                <li key={s.label}>
                  <button
                    onClick={async () => {
                      setMenuOpen(false);
                      await onSimulate(s);
                    }}
                  >
                    {s.label}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>

      {error && <p className="error">Could not load the inbox: {error}</p>}
      {emails?.length === 0 && <p className="empty">No email yet. Use “Simulate email” to send one.</p>}

      <ul className="email-list">
        {emails?.map((e) => (
          <li key={e.id}>
            <button className={`email-row ${e.id === selectedId ? "selected" : ""}`} onClick={() => onSelect(e.id)}>
              <div className="email-row-top">
                <span className="from">{e.from_address}</span>
                <span className="muted small">{shortDate(e.received_at)}</span>
              </div>
              <div className="subject">{e.subject || "(no subject)"}</div>
              <div className="badges">
                <StatusBadge status={e.status} />
                <CategoryBadge category={e.category} />
              </div>
            </button>
          </li>
        ))}
      </ul>
    </aside>
  );
}
