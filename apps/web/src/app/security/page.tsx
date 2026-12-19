"use client";

import Link from "next/link";
import { Kpis, Loaded, Page, Panel, Status, Table, useLoad, type Kpi } from "@/components/ui";

interface SecurityData {
  kpis: Kpi[];
  permissions: { agent: string; status: string; read_tools: string[]; write_tools: string[] }[];
}

const ROLES = [
  ["Viewer", "Reads business data and documents of their department"],
  ["Manager", "Also enters and changes records, and approves proposals of agents and colleagues"],
  ["Admin", "Also manages members, agent permissions, connectors, billing and accounting periods"],
  ["Owner", "Also appoints owners and can close the workspace"],
];

const list = (tools: string[]) => (tools.length ? <span className="mono text-xs">{tools.join(", ")}</span> : "—");

export default function SecurityPage() {
  const state = useLoad<SecurityData>("/api/v1/dashboard/security");
  return (
    <Page title="Security" subtitle="Roles and agent permissions" actions={<Link href="/audit" className="btn btn-secondary text-xs">Audit log</Link>}>
      <Loaded state={state}>
        {(data) => (
          <>
            <Kpis items={data.kpis} />
            <Panel title="What agents may do">
              <Table empty="No agents yet." head={["Agent", "Status", "May read with", "May propose changes with"]}
                rows={data.permissions.map((p, i) => ({ key: `${i}`, cells: [p.agent, <Status key="s" value={p.status} />, list(p.read_tools), list(p.write_tools)] }))} />
            </Panel>
          </>
        )}
      </Loaded>
      <Panel title="What people may do">
        <Table empty="" head={["Role", "Rights"]} rows={ROLES.map(([role, rights]) => ({ key: role, cells: [role, rights] }))} />
      </Panel>
    </Page>
  );
}
