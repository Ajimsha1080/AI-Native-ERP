"use client";

import { useState } from "react";
import { Button, Labeled, Loaded, Modal, Notice, Page, Panel, Status, Table, formStyle, formatDate, inputStyle, useAction, useLoad } from "@/components/ui";
import { Latest, formValues, today } from "@/components/erp";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";

interface Employee {
  id: string;
  first_name: string;
  last_name: string;
  email: string | null;
  job_title: string | null;
  hire_date: string;
}

interface Leave {
  id: string;
  employee_id: string;
  leave_type: string;
  start_date: string;
  end_date: string;
  status: string;
}

type Form = { kind: "employee" | "department" | "leave" } | { kind: "reject"; leave: Leave };
const TITLES = { employee: "New employee", department: "New department", leave: "New leave request", reject: "Reject leave" };

export default function HrPage() {
  const { user, canPerform } = useAuth();
  // The API refuses HR data to viewers, so do not ask for it
  const allowed = canPerform(["owner", "admin", "manager"]);
  if (user && !allowed) return <Page title="People" subtitle="Employees and leave"><p className="text-sm">Only managers can see employee data.</p></Page>;
  return <Hr />;
}

function Hr() {
  const employees = useLoad<Employee[]>("/api/v1/hr/employees?page_size=100");
  const departments = useLoad<{ id: string; name: string; code: string }[]>("/api/v1/hr/departments");
  const leaves = useLoad<Leave[]>("/api/v1/hr/leave-requests?page_size=100");
  const { busy, notice, run } = useAction();
  const [form, setForm] = useState<Form | null>(null);

  const change = async (action: () => Promise<unknown>, text: string) => {
    if (await run(action, text)) {
      setForm(null);
      employees.reload();
      departments.reload();
      leaves.reload();
    }
  };
  const save = (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!form) return;
    const values = formValues(e.currentTarget);
    if (form.kind === "reject") return change(() => apiClient.post(`/api/v1/hr/leave-requests/${form.leave.id}/reject`, values), "The request is rejected.");
    const path = { employee: "employees", department: "departments", leave: "leave-requests" }[form.kind];
    return change(() => apiClient.post(`/api/v1/hr/${path}`, values), "Saved.");
  };
  const name = (id: string) => {
    const employee = employees.data?.find((e) => e.id === id);
    return employee ? `${employee.first_name} ${employee.last_name}` : "—";
  };

  return (
    <Page title="People" subtitle="Employees and leave" actions={
      <>
        <Button onClick={() => setForm({ kind: "department" })}>New department</Button>
        <Button onClick={() => setForm({ kind: "leave" })}>New leave request</Button>
        <Button primary onClick={() => setForm({ kind: "employee" })}>New employee</Button>
      </>
    }>
      <Notice notice={notice} />
      <Panel title="Leave requests">
        <Loaded state={leaves}>
          {(list) => (
            <Table empty="No leave requests." head={["Employee", "Type", "From", "To", "Status", "Actions"]}
              rows={list.map((l) => ({
                key: l.id,
                cells: [
                  name(l.employee_id), l.leave_type, formatDate(l.start_date), formatDate(l.end_date), <Status key="s" value={l.status} />,
                  l.status === "pending" ? (
                    <div key="x" style={{ display: "flex", gap: "6px" }}>
                      <Button small disabled={busy} onClick={() => change(() => apiClient.post(`/api/v1/hr/leave-requests/${l.id}/approve`), "The request is approved.")}>Approve</Button>
                      <Button small danger disabled={busy} onClick={() => setForm({ kind: "reject", leave: l })}>Reject</Button>
                    </div>
                  ) : "—",
                ],
              }))} />
          )}
        </Loaded>
      </Panel>
      <Panel title="Employees">
        <Loaded state={employees}>
          {(list) => (
            <>
              <Table empty="No employees yet." head={["Name", "Job title", "Email", "Hired"]}
                rows={list.map((e) => ({ key: e.id, cells: [`${e.first_name} ${e.last_name}`, e.job_title || "—", e.email || "—", formatDate(e.hire_date)] }))} />
              <Latest count={list.length} />
            </>
          )}
        </Loaded>
      </Panel>
      {form && (
        <Modal title={TITLES[form.kind]} onClose={() => setForm(null)}>
          <form onSubmit={save} style={formStyle}>
            {form.kind === "employee" && (
              <>
                <Labeled label="First name"><input name="first_name" required maxLength={100} style={inputStyle} /></Labeled>
                <Labeled label="Last name"><input name="last_name" required maxLength={100} style={inputStyle} /></Labeled>
                <Labeled label="Hired on"><input name="hire_date" type="date" required defaultValue={today()} style={inputStyle} /></Labeled>
                <Labeled label="Job title (optional)"><input name="job_title" maxLength={255} style={inputStyle} /></Labeled>
                <Labeled label="Email (optional)"><input name="email" type="email" style={inputStyle} /></Labeled>
                <Labeled label="Department (optional)"><select name="department_id" style={inputStyle}><option value="">None</option>{departments.data?.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select></Labeled>
              </>
            )}
            {form.kind === "department" && (
              <>
                <Labeled label="Name"><input name="name" required maxLength={255} style={inputStyle} /></Labeled>
                <Labeled label="Code"><input name="code" required maxLength={50} style={inputStyle} /></Labeled>
              </>
            )}
            {form.kind === "leave" && (
              <>
                <Labeled label="Employee"><select name="employee_id" required style={inputStyle}><option value="">Choose...</option>{employees.data?.map((e) => <option key={e.id} value={e.id}>{e.first_name} {e.last_name}</option>)}</select></Labeled>
                <Labeled label="Type"><select name="leave_type" style={inputStyle}>{["annual", "sick", "maternity", "paternity", "unpaid", "other"].map((t) => <option key={t}>{t}</option>)}</select></Labeled>
                <Labeled label="From"><input name="start_date" type="date" required defaultValue={today()} style={inputStyle} /></Labeled>
                <Labeled label="To"><input name="end_date" type="date" required defaultValue={today()} style={inputStyle} /></Labeled>
                <Labeled label="Reason (optional)"><input name="reason" style={inputStyle} /></Labeled>
              </>
            )}
            {form.kind === "reject" && <Labeled label="Reason"><textarea name="reason" required maxLength={1000} rows={3} style={inputStyle} /></Labeled>}
            <Notice notice={notice} />
            <Button primary type="submit" disabled={busy}>Save</Button>
          </form>
        </Modal>
      )}
    </Page>
  );
}
