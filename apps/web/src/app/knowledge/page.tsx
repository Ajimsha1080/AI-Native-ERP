"use client";

import { useState } from "react";
import { Button, Kpis, Labeled, Loaded, Modal, Notice, Page, Panel, Status, Table, formStyle, formatDate, inputStyle, useAction, useLoad, type Kpi } from "@/components/ui";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";

interface Doc {
  id: string;
  name: string;
  category: string;
  department: string;
  size: string | number;
  chunks: number;
  created_at: string;
  status: string;
}

const fileSize = (size: string | number) => (typeof size === "number" ? `${Math.ceil(size / 1024).toLocaleString()} KB` : size);

export default function KnowledgePage() {
  const { canPerform } = useAuth();
  const canEdit = canPerform(["owner", "admin", "manager"]);
  const state = useLoad<{ kpis: Kpi[]; documents: Doc[] }>("/api/v1/dashboard/knowledge");
  const { busy, notice, run } = useAction();
  const [search, setSearch] = useState("");
  const [uploading, setUploading] = useState(false);

  const upload = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    for (const key of ["name", "access_level"]) if (!form.get(key)) form.delete(key);
    if (await run(() => apiClient.upload("/api/v1/knowledge/upload", form), "The document is indexed and can be searched.")) {
      setUploading(false);
      state.reload();
    }
  };
  const remove = async (doc: Doc) => {
    if (!window.confirm(`Delete "${doc.name}"?`)) return;
    if (await run(() => apiClient.delete(`/api/v1/knowledge/documents/${doc.id}`), "The document was deleted.")) state.reload();
  };

  return (
    <Page title="Knowledge Base" subtitle="Documents that the assistant can cite" actions={canEdit && <Button primary onClick={() => setUploading(true)}>Upload document</Button>}>
      <Notice notice={notice} />
      <Loaded state={state}>
        {(data) => {
          const term = search.toLowerCase();
          const documents = data.documents.filter((d) => `${d.name} ${d.category} ${d.department}`.toLowerCase().includes(term));
          return (
            <>
              <Kpis items={data.kpis || []} />
              <Panel title="Documents" actions={<input aria-label="Search documents" placeholder="Search..." value={search} onChange={(e) => setSearch(e.target.value)} style={{ ...inputStyle, width: "240px" }} />}>
                <Table
                  empty={data.documents.length ? "No document matches your search." : "No documents yet."}
                  head={["Name", "Category", "Readable by", "Size", "Passages", "Added", "Status", ...(canEdit ? ["Actions"] : [])]}
                  rows={documents.map((d) => ({
                    key: d.id,
                    cells: [
                      <span key="n" className="font-medium">{d.name}</span>, d.category, !d.department || d.department === "global" ? "Everyone" : d.department,
                      fileSize(d.size), d.chunks, formatDate(d.created_at), <Status key="s" value={d.status} />,
                      ...(canEdit ? [<Button key="x" small danger disabled={busy} onClick={() => remove(d)}>Delete</Button>] : []),
                    ],
                  }))}
                />
              </Panel>
            </>
          );
        }}
      </Loaded>
      {uploading && (
        <Modal title="Upload document" onClose={() => setUploading(false)}>
          <form onSubmit={upload} style={formStyle}>
            <Labeled label="File" hint="PDF, Word (.docx), Excel (.xlsx), CSV, text or an image.">
              <input name="file" type="file" required accept=".pdf,.docx,.xlsx,.csv,.txt,.md,.png,.jpg,.jpeg,.webp" style={inputStyle} />
            </Labeled>
            <Labeled label="Title (optional)"><input name="name" maxLength={255} style={inputStyle} /></Labeled>
            <Labeled label="Department that may read it" hint="Leave it empty for everyone in the workspace. Owners and admins can read all documents.">
              <input name="access_level" maxLength={50} style={inputStyle} />
            </Labeled>
            <Notice notice={notice} />
            <Button primary type="submit" disabled={busy}>{busy ? "Reading and indexing..." : "Upload"}</Button>
          </form>
        </Modal>
      )}
    </Page>
  );
}
