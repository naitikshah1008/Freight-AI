import { useEffect, useState } from "react";
import { api } from "./api";
import { EmailView } from "./components/EmailView";
import { Inbox } from "./components/Inbox";
import type { Sample } from "./samples";
import type { Tenant } from "./types";
import { usePolling } from "./usePolling";

export default function App() {
  const [tenants, setTenants] = useState<Tenant[]>([]);
  const [tenantId, setTenantId] = useState<string | null>(localStorage.getItem("tenantId"));
  const [user, setUser] = useState(localStorage.getItem("user") ?? "Naitik");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [notice, setNotice] = useState<string>();

  useEffect(() => {
    api.tenants().then((ts) => {
      setTenants(ts);
      setTenantId((current) => (ts.some((t) => t.id === current) ? current : (ts[0]?.id ?? null)));
    });
  }, []);
  useEffect(() => {
    if (tenantId) localStorage.setItem("tenantId", tenantId);
    setSelectedId(null); // another tenant's email must never stay on screen
  }, [tenantId]);
  useEffect(() => localStorage.setItem("user", user), [user]);

  const inbox = usePolling(tenantId, () => api.emails(tenantId!));
  const detail = usePolling(tenantId && selectedId ? `${tenantId}/${selectedId}` : null, () =>
    api.email(tenantId!, selectedId!),
  );
  const tenant = tenants.find((t) => t.id === tenantId);

  const decide = async (call: () => ReturnType<typeof api.approve>) => {
    try {
      detail.setData(await call());
      setNotice(undefined);
    } catch (e) {
      setNotice((e as Error).message); // e.g. 409 "Draft was already approved"
      detail.refresh();
    }
    inbox.refresh();
  };

  const simulate = async (sample: Sample) => {
    if (!tenant) return;
    const { email_id } = await api.simulate(tenant.slug, sample);
    inbox.refresh();
    setSelectedId(email_id);
  };

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="logo">▲</span> Freight AI
          <span className="tagline">AI drafts. Humans approve.</span>
        </div>
        <div className="topbar-controls">
          <label>
            Brokerage
            <select value={tenantId ?? ""} onChange={(e) => setTenantId(e.target.value)}>
              {tenants.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            Signed in as
            <input value={user} onChange={(e) => setUser(e.target.value)} size={10} />
          </label>
        </div>
      </header>

      <main className="layout">
        <Inbox
          emails={inbox.data}
          error={inbox.error}
          selectedId={selectedId}
          onSelect={setSelectedId}
          onSimulate={simulate}
        />
        <section className="detail">
          {notice && (
            <div className="banner banner-warn" onClick={() => setNotice(undefined)}>
              {notice}
            </div>
          )}
          {!selectedId && <p className="empty">Select an email to review the AI's work.</p>}
          {selectedId && detail.error && <p className="error">{detail.error}</p>}
          {detail.data && (
            <EmailView
              email={detail.data}
              onApprove={(body) => decide(() => api.approve(tenantId!, user, selectedId!, body))}
              onReject={(reason) => decide(() => api.reject(tenantId!, user, selectedId!, reason || undefined))}
            />
          )}
        </section>
      </main>
    </div>
  );
}
