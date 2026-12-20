"use client";

import { useState } from "react";
import { Button, Labeled, Loaded, Modal, Notice, Page, Panel, Status, Table, formStyle, formatDate, inputStyle, useAction, useLoad } from "@/components/ui";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useConfirm } from "@/components/ds/ConfirmDialog";

interface Organization {
  id: string;
  name: string;
  email: string | null;
  direct_approval_limit: string | null;
}

interface Member {
  id: string;
  email: string;
  full_name: string;
  role: string;
  department: string | null;
  mfa_enabled: boolean;
  status: string;
  created_at: string | null;
}

const ROLES = ["viewer", "manager", "admin", "owner"];
const TABS = { workspace: "Workspace", team: "Team members", security: "My sign-in security" } as const;
type Tab = keyof typeof TABS;

export default function SettingsPage() {
  const [tab, setTab] = useState<Tab>("workspace");
  return (
    <Page title="Settings" subtitle="Workspace, members and sign-in security">
      <div style={{ display: "flex", gap: "8px" }}>
        {(Object.keys(TABS) as Tab[]).map((key) => (
          <Button key={key} primary={tab === key} onClick={() => setTab(key)}>{TABS[key]}</Button>
        ))}
      </div>
      {tab === "workspace" && <Workspace />}
      {tab === "team" && <Team />}
      {tab === "security" && <Security />}
    </Page>
  );
}

function Workspace() {
  const { user } = useAuth();
  const state = useLoad<Organization>(user?.organization_id ? `/api/v1/organizations/${user.organization_id}` : null);
  return <Loaded state={state}>{(organization) => <WorkspaceForm organization={organization} />}</Loaded>;
}

function WorkspaceForm({ organization }: { organization: Organization }) {
  const { canPerform, user, logout } = useAuth();
  const isAdmin = canPerform(["owner", "admin"]);
  const { busy, notice, run } = useAction();
  const [name, setName] = useState(organization.name);
  const [email, setEmail] = useState(organization.email || "");
  const [limit, setLimit] = useState(organization.direct_approval_limit || "");
  const [deleting, setDeleting] = useState(false);
  const [confirmation, setConfirmation] = useState("");

  const save = (e: React.FormEvent) => {
    e.preventDefault();
    run(
      () => apiClient.patch(`/api/v1/organizations/${organization.id}`, { name, email: email || null, direct_approval_limit: limit || null }),
      "Saved."
    );
  };

  const download = () =>
    run(async () => {
      const data = await apiClient.get("/api/v1/compliance/export");
      const link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
      link.download = "workspace-export.json";
      link.click();
      URL.revokeObjectURL(link.href);
    }, "The export was downloaded.");

  const remove = async (e: React.FormEvent) => {
    e.preventDefault();
    const done = await run(
      () => apiClient.post(`/api/v1/compliance/delete-account?confirm_text=${encodeURIComponent(confirmation)}`),
      "The workspace is closed."
    );
    if (done) await logout();
  };

  return (
    <>
      <Notice notice={notice} />
      <Panel title="Workspace">
        <form onSubmit={save} style={{ ...formStyle, maxWidth: "460px" }}>
          <Labeled label="Name">
            <input required minLength={2} disabled={!isAdmin} value={name} onChange={(e) => setName(e.target.value)} style={inputStyle} />
          </Labeled>
          <Labeled label="Contact email">
            <input type="email" disabled={!isAdmin} value={email} onChange={(e) => setEmail(e.target.value)} style={inputStyle} />
          </Labeled>
          <Labeled
            label="Second person required above"
            hint="Payments, stock changes, purchase orders and journal entries above this amount wait for another manager. Leave it empty to switch this off. Changes proposed by AI agents always need approval."
          >
            <input type="number" min="0" step="0.01" disabled={!isAdmin} value={limit} onChange={(e) => setLimit(e.target.value)} style={inputStyle} placeholder="Off" />
          </Labeled>
          {isAdmin && <div><Button primary type="submit" disabled={busy}>Save</Button></div>}
        </form>
      </Panel>
      {isAdmin && (
        <Panel title="Your data">
          <div style={{ display: "flex", gap: "8px" }}>
            <Button onClick={download} disabled={busy}>Download workspace data</Button>
            {user?.role === "owner" && <Button danger onClick={() => setDeleting(true)}>Delete workspace</Button>}
          </div>
        </Panel>
      )}
      {deleting && (
        <Modal title="Delete workspace" onClose={() => setDeleting(false)}>
          <form onSubmit={remove} style={formStyle}>
            <p className="text-sm">
              All members lose access immediately. After 30 days, all data of this workspace is erased permanently.
            </p>
            <Labeled label="Type DELETE-MY-DATA to confirm">
              <input required pattern="DELETE-MY-DATA" value={confirmation} onChange={(e) => setConfirmation(e.target.value)} style={inputStyle} />
            </Labeled>
            <Notice notice={notice} />
            <Button danger type="submit" disabled={busy}>Delete workspace</Button>
          </form>
        </Modal>
      )}
    </>
  );
}

const EMPTY_INVITE = { email: "", first_name: "", last_name: "", role: "viewer", department: "" };

function Team() {
  const { user, canPerform } = useAuth();
  const isAdmin = canPerform(["owner", "admin"]);
  const roles = user?.role === "owner" ? ROLES : ROLES.filter((r) => r !== "owner");
  const [page, setPage] = useState(1);
  const state = useLoad<{ items: Member[]; total: number }>(`/api/v1/users?page=${page}&page_size=20`);
  const { busy, notice, run } = useAction();
  const confirm = useConfirm();
  const [inviting, setInviting] = useState(false);
  const [invite, setInvite] = useState(EMPTY_INVITE);

  const change = async (action: () => Promise<unknown>, text: string) => {
    await run(action, text);
    state.reload();
  };
  const sendInvite = async (e: React.FormEvent) => {
    e.preventDefault();
    const done = await run(
      () => apiClient.post("/api/v1/users/invite", { ...invite, department: invite.department || null }),
      `${invite.email} was invited.`
    );
    if (done) {
      setInviting(false);
      setInvite(EMPTY_INVITE);
      state.reload();
    }
  };
  const field = (key: keyof typeof EMPTY_INVITE) => ({
    style: inputStyle,
    value: invite[key],
    onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setInvite({ ...invite, [key]: e.target.value }),
  });

  return (
    <>
      <Notice notice={notice} />
      <Panel title="Team members" actions={isAdmin && <Button primary onClick={() => setInviting(true)}>Invite member</Button>}>
        <p className="text-xs text-dim" style={{ marginBottom: "16px" }}>
          The department decides which department documents a viewer or manager can read. Owners and admins read all documents.
        </p>
        <Loaded state={state}>
          {(members) => {
            const pages = Math.max(1, Math.ceil(members.total / 20));
            return (
              <>
                <Table
                  empty="No members."
                  head={["Member", "Role", "Department", "Second factor", "Status", "Joined", ...(isAdmin ? ["Actions"] : [])]}
                  rows={members.items.map((m) => {
                    const editable = isAdmin && m.id !== user?.id && (m.role !== "owner" || user?.role === "owner");
                    return {
                      key: m.id,
                      cells: [
                        <div key="m"><div className="font-medium">{m.full_name}</div><div className="text-xs text-dim">{m.email}</div></div>,
                        editable ? (
                          <select key="r" aria-label={`Role of ${m.email}`} value={m.role} disabled={busy} style={inputStyle}
                            onChange={(e) => change(() => apiClient.patch(`/api/v1/users/${m.id}/role`, { role: e.target.value }), "Role changed.")}>
                            {roles.map((r) => <option key={r}>{r}</option>)}
                          </select>
                        ) : m.role,
                        isAdmin ? (
                          <input key="d" aria-label={`Department of ${m.email}`} defaultValue={m.department || ""} maxLength={50} disabled={busy} style={inputStyle} placeholder="None"
                            onBlur={(e) => {
                              const department = e.target.value.trim();
                              if (department !== (m.department || ""))
                                change(() => apiClient.patch(`/api/v1/users/${m.id}/department`, { department: department || null }), "Department changed.");
                            }} />
                        ) : m.department || "—",
                        m.mfa_enabled ? "On" : "Off",
                        <Status key="s" value={m.status} />,
                        formatDate(m.created_at),
                        ...(isAdmin ? [editable ? (
                          <div key="a" style={{ display: "flex", gap: "6px" }}>
                            {m.mfa_enabled && (
                              <Button small disabled={busy} onClick={async () => {
                                if (await confirm({ title: "Reset second factor?", description: `Remove the authenticator second factor for ${m.email}?`, confirmLabel: "Reset", danger: true }))
                                  change(() => apiClient.post(`/api/v1/users/${m.id}/mfa/reset`), "Second factor removed.");
                              }}>Reset second factor</Button>
                            )}
                            <Button small danger disabled={busy} onClick={async () => {
                              if (await confirm({ title: `Remove ${m.email}?`, description: "They will immediately lose access to this workspace.", confirmLabel: "Remove", danger: true }))
                                change(() => apiClient.delete(`/api/v1/users/${m.id}`), "Member removed.");
                            }}>Remove</Button>
                          </div>
                        ) : "—"] : []),
                      ],
                    };
                  })}
                />
                {pages > 1 && (
                  <div style={{ display: "flex", gap: "8px", alignItems: "center", marginTop: "16px" }}>
                    <Button disabled={page === 1} onClick={() => setPage(page - 1)}>Previous</Button>
                    <span className="text-xs text-dim">Page {page} of {pages}</span>
                    <Button disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</Button>
                  </div>
                )}
              </>
            );
          }}
        </Loaded>
      </Panel>
      {inviting && (
        <Modal title="Invite member" onClose={() => setInviting(false)}>
          <form onSubmit={sendInvite} style={formStyle}>
            <Labeled label="Email"><input required type="email" {...field("email")} /></Labeled>
            <Labeled label="First name"><input required {...field("first_name")} /></Labeled>
            <Labeled label="Last name"><input required {...field("last_name")} /></Labeled>
            <Labeled label="Role">
              <select {...field("role")}>{roles.map((r) => <option key={r}>{r}</option>)}</select>
            </Labeled>
            <Labeled label="Department (optional)"><input maxLength={50} {...field("department")} /></Labeled>
            <Notice notice={notice} />
            <Button primary type="submit" disabled={busy}>Send invitation</Button>
          </form>
        </Modal>
      )}
    </>
  );
}

function Security() {
  const me = useLoad<{ mfa_enabled: boolean }>("/api/v1/auth/me");
  const { busy, notice, run } = useAction();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [secret, setSecret] = useState<{ secret: string; uri: string } | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);

  const submit = async (e: React.FormEvent, enabled: boolean) => {
    e.preventDefault();
    let done: boolean;
    if (enabled) {
      done = await run(() => apiClient.post("/api/v1/auth/mfa/disable", { password, code }), "The second factor is off.");
      if (done) {
        setCodes(null);
        me.reload();
      }
    } else if (!secret) {
      done = await run(async () => setSecret(await apiClient.post("/api/v1/auth/mfa/setup", { password })), "Add the key to your app, then enter its code.");
    } else {
      done = await run(async () => setCodes((await apiClient.post("/api/v1/auth/mfa/enable", { code })).recovery_codes), "The second factor is on.");
      if (done) {
        setSecret(null);
        me.reload();
      }
    }
    if (done) setPassword("");
    setCode("");
  };

  return (
    <Panel title="Second factor">
      <Loaded state={me}>
        {({ mfa_enabled: enabled }) => (
          <div style={{ ...formStyle, maxWidth: "460px" }}>
            <p className="text-sm">
              {enabled ? "Signing in asks for a code from your authenticator app." : "Protect your account with a code from an authenticator app."}
            </p>
            <Notice notice={notice} />
            {codes && (
              <div>
                <p className="text-sm font-semibold">Save these recovery codes now. They are shown only once, and each works once.</p>
                <pre className="mono text-sm" style={{ padding: "12px", background: "var(--surface-2)", borderRadius: "8px" }}>{codes.join("\n")}</pre>
              </div>
            )}
            <form onSubmit={(e) => submit(e, enabled)} style={formStyle}>
              {secret ? (
                <div>
                  <p className="text-xs text-dim">In the app, choose to enter a setup key and select “time-based”.</p>
                  <code className="mono" style={{ display: "block", padding: "12px", background: "var(--surface-2)", borderRadius: "8px", wordBreak: "break-all" }}>{secret.secret}</code>
                  <a href={secret.uri} className="text-xs">Open in an app on this device</a>
                </div>
              ) : (
                <Labeled label="Your password">
                  <input required type="password" autoComplete="current-password" style={inputStyle} value={password} onChange={(e) => setPassword(e.target.value)} />
                </Labeled>
              )}
              {(enabled || secret) && (
                <Labeled label={enabled ? "Code or recovery code" : "Code from the app"}>
                  <input required autoComplete="one-time-code" style={inputStyle} value={code} onChange={(e) => setCode(e.target.value)} />
                </Labeled>
              )}
              <div><Button primary={!enabled} danger={enabled} type="submit" disabled={busy}>{enabled ? "Turn off" : secret ? "Turn on" : "Set up"}</Button></div>
            </form>
          </div>
        )}
      </Loaded>
    </Panel>
  );
}
