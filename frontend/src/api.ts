import type { EmailDetail, EmailSummary, Tenant } from "./types";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

interface Options {
  tenantId?: string; // sent as X-Tenant-ID; the backend's row-level security scopes everything to it
  user?: string; // sent as X-User (demo stand-in for a signed-in user)
  method?: "GET" | "POST";
  body?: unknown;
}

async function request<T>(path: string, { tenantId, user, method = "GET", body }: Options = {}): Promise<T> {
  const headers: Record<string, string> = {};
  if (tenantId) headers["X-Tenant-ID"] = tenantId;
  if (user) headers["X-User"] = user;
  if (body !== undefined) headers["Content-Type"] = "application/json";

  const resp = await fetch(`/api${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!resp.ok) {
    const detail = await resp.json().then((d) => d.detail, () => resp.statusText);
    throw new ApiError(resp.status, typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return resp.json() as Promise<T>;
}

export const api = {
  tenants: () => request<Tenant[]>("/tenants"),

  emails: (tenantId: string) => request<EmailSummary[]>("/emails", { tenantId }),

  email: (tenantId: string, id: string) => request<EmailDetail>(`/emails/${id}`, { tenantId }),

  approve: (tenantId: string, user: string, id: string, body?: string) =>
    request<EmailDetail>(`/emails/${id}/draft/approve`, { tenantId, user, method: "POST", body: { body } }),

  reject: (tenantId: string, user: string, id: string, reason?: string) =>
    request<EmailDetail>(`/emails/${id}/draft/reject`, { tenantId, user, method: "POST", body: { reason } }),

  simulate: (tenantSlug: string, email: { from_address: string; subject: string; text: string }) =>
    request<{ email_id: string }>("/dev/inbound-email", {
      method: "POST",
      body: { tenant_slug: tenantSlug, ...email },
    }),
};
