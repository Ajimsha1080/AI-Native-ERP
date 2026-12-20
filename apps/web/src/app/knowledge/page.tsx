"use client";

import { useEffect, useState } from "react";
import { Button, Labeled, Loaded, Modal, Notice, Page, Panel, Status, Table, formStyle, formatDate, inputStyle, useAction, useLoad } from "@/components/ui";
import { apiClient } from "@/lib/api-client";
import { useAuth } from "@/lib/auth-context";
import { useConfirm } from "@/components/ds/ConfirmDialog";

interface Doc {
  id: string;
  name: string;
  category: string;
  department: string;
  file_size?: number | null;
  chunk_count?: number;
  is_indexed: boolean;
  status: string;
  processing_error?: string | null;
  created_at: string;
}

const fileSize = (size?: number | null) => (typeof size === "number" ? `${Math.ceil(size / 1024).toLocaleString()} KB` : "—");
const PAGE_SIZE = 20;

export default function KnowledgePage() {
  const { canPerform } = useAuth();
  const canEdit = canPerform(["owner", "admin", "manager"]);
  const [page, setPage] = useState(1);
  const state = useLoad<Doc[]>(`/api/v1/knowledge/documents?page=${page}&page_size=${PAGE_SIZE}`);
  const { busy, notice, run } = useAction();
  const confirm = useConfirm();
  const [search, setSearch] = useState("");
  const [uploading, setUploading] = useState(false);

  // Auto-refresh while any document is pending or processing
  useEffect(() => {
    const docs = state.data || [];
    const active = docs.some((d) => d.status === "pending" || d.status === "processing");
    if (!active) return;
    const timer = window.setInterval(() => state.reload(), 4000);
    return () => window.clearInterval(timer);
  }, [state]);

  const upload = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    for (const key of ["name", "access_level"]) if (!form.get(key)) form.delete(key);
    if (await run(() => apiClient.upload("/api/v1/knowledge/upload", form), "Document uploaded and queued for indexing.")) {
      setUploading(false);
      state.reload();
    }
  };
  const retry = async (doc: Doc) => {
    if (await run(() => apiClient.post(`/api/v1/knowledge/documents/${doc.id}/retry`, {}), `Retry queued for "${doc.name}".`)) {
      state.reload();
    }
  };
  const remove = async (doc: Doc) => {
    const ok = await confirm({ title: `Delete "${doc.name}"?`, description: "This document and its indexed chunks will be permanently removed.", confirmLabel: "Delete", danger: true });
    if (!ok) return;
    if (await run(() => apiClient.delete(`/api/v1/knowledge/documents/${doc.id}`), "The document was deleted.")) state.reload();
  };

  return (
    <Page title="Knowledge Base" subtitle="Documents that the assistant can cite" actions={canEdit && <Button primary onClick={() => setUploading(true)}>Upload document</Button>}>
      <Notice notice={notice} />
      <Loaded state={state}>
        {(docs) => {
          const term = search.toLowerCase();
          const documents = docs.filter((d) => `${d.name} ${d.category} ${d.department} ${d.status}`.toLowerCase().includes(term));
          return (
            <Panel title="Documents" actions={<input aria-label="Search documents" placeholder="Search..." value={search} onChange={(e) => setSearch(e.target.value)} style={{ ...inputStyle, width: "240px" }} />}>
              <Table
                empty={docs.length ? "No document matches your search." : "No documents yet."}
                head={["Name", "Category", "Readable by", "Size", "Passages", "Added", "Status", ...(canEdit ? ["Actions"] : [])]}
                rows={documents.map((d) => ({
                  key: d.id,
                  cells: [
                    <span key="n" className="font-medium">{d.name}</span>,
                    d.category,
                    !d.department || d.department === "global" ? "Everyone" : d.department,
                    fileSize(d.file_size),
                    d.chunk_count ?? 0,
                    formatDate(d.created_at),
                    <div key="s">
                      <Status value={d.status} />
                      {d.processing_error && (
                        <div style={{ fontSize: "11px", color: "var(--danger)", marginTop: "4px", maxWidth: "240px" }}>
                          {d.processing_error}
                        </div>
                      )}
                    </div>,
                    ...(canEdit ? [
                      <div key="a" style={{ display: "flex", gap: "6px" }}>
                        {d.status === "failed" && <Button small disabled={busy} onClick={() => retry(d)}>Retry</Button>}
                        <Button small danger disabled={busy} onClick={() => remove(d)}>Delete</Button>
                      </div>,
                    ] : []),
                  ],
                }))}
              />
              <div style={{ display: "flex", gap: "8px", justifyContent: "flex-end", marginTop: "12px" }}>
                <Button small disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>Previous</Button>
                <span style={{ fontSize: "12px", color: "var(--text-dim)", alignSelf: "center" }}>Page {page}</span>
                <Button small disabled={docs.length < PAGE_SIZE} onClick={() => setPage((p) => p + 1)}>Next</Button>
              </div>
            </Panel>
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
            <Button primary type="submit" disabled={busy}>{busy ? "Uploading..." : "Upload"}</Button>
          </form>
        </Modal>
      )}
    </Page>
  );
}
