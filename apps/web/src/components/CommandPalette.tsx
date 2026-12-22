"use client";

import { useState, useEffect, useRef } from "react";
import { useRouter } from "next/navigation";
import { apiClient } from "@/lib/api-client";
import { Icon } from "./Icon";

interface PaletteItem {
  id: string;
  label: string;
  hint?: string;
  icon: string;
  action: string;
  type: "Records" | "Actions" | "Pages";
}

const COMMANDS: PaletteItem[] = [
  { id: "ai", label: "Ask AI", icon: "sparkles", action: "/", type: "Actions" },
  { id: "wf", label: "Create workflow", icon: "zap", action: "/workflows", type: "Actions" },
  { id: "app", label: "Review approvals", icon: "check", action: "/approvals", type: "Pages" },
  { id: "fin", label: "Finance", icon: "wallet", action: "/finance", type: "Pages" },
  { id: "sal", label: "Sales", icon: "cart", action: "/sales", type: "Pages" },
  { id: "inv", label: "Inventory", icon: "box", action: "/inventory", type: "Pages" },
  { id: "pro", label: "Procurement", icon: "truck", action: "/procurement", type: "Pages" },
  { id: "agt", label: "Agents", icon: "bot", action: "/agents", type: "Pages" },
  { id: "act", label: "Agent activity", icon: "activity", action: "/activity", type: "Pages" },
  { id: "erp", label: "Integrations", icon: "plug", action: "/connectors", type: "Pages" },
  { id: "kb", label: "Knowledge base", icon: "book", action: "/knowledge", type: "Pages" },
  { id: "set", label: "Settings", icon: "settings", action: "/settings", type: "Pages" },
];

const GROUP_ORDER: PaletteItem["type"][] = ["Records", "Actions", "Pages"];

type Row = Record<string, unknown>;
const text = (value: unknown) => (typeof value === "string" ? value : value == null ? "" : String(value));

/** Matching customers, invoices, products and vendors. Sources the user may not read are skipped. */
async function searchRecords(q: string): Promise<PaletteItem[]> {
  const term = encodeURIComponent(q);
  const sources: { path: string; map: (r: Row) => PaletteItem }[] = [
    {
      path: `/api/v1/sales/customers?page_size=4&search=${term}`,
      map: (r) => ({ id: `c-${text(r.id)}`, label: text(r.name), hint: "Customer", icon: "user", action: "/sales", type: "Records" }),
    },
    {
      path: `/api/v1/sales/invoices?page_size=4&search=${term}`,
      map: (r) => ({ id: `i-${text(r.id)}`, label: text(r.invoice_number), hint: "Invoice", icon: "file", action: "/finance", type: "Records" }),
    },
    {
      path: `/api/v1/inventory/products?page_size=4&search=${term}`,
      map: (r) => ({
        id: `p-${text(r.id)}`,
        label: [text(r.sku), text(r.name)].filter(Boolean).join(" · "),
        hint: "Product",
        icon: "tag",
        action: `/inventory?search=${encodeURIComponent(text(r.sku) || q)}`,
        type: "Records",
      }),
    },
    {
      path: `/api/v1/purchasing/vendors?page_size=4&search=${term}`,
      map: (r) => ({ id: `v-${text(r.id)}`, label: text(r.name), hint: "Vendor", icon: "truck", action: "/procurement", type: "Records" }),
    },
  ];
  const settled = await Promise.allSettled(sources.map((s) => apiClient.get(s.path)));
  return settled.flatMap((result, i) =>
    result.status === "fulfilled" && Array.isArray(result.value)
      ? (result.value as Row[]).map(sources[i].map).filter((item) => item.label)
      : []
  );
}

export default function CommandPalette() {
  const [isOpen, setIsOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [records, setRecords] = useState<PaletteItem[]>([]);
  const [searching, setSearching] = useState(false);
  const router = useRouter();
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setIsOpen((prev) => !prev);
      }
      if (e.key === "Escape" && isOpen) {
        setIsOpen(false);
      }
    };
    const handleOpenEvent = () => setIsOpen(true);
    window.addEventListener("keydown", handleKeyDown);
    window.addEventListener("open-command-palette", handleOpenEvent);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
      window.removeEventListener("open-command-palette", handleOpenEvent);
    };
  }, [isOpen]);

  useEffect(() => {
    if (isOpen) {
      setQuery("");
      setRecords([]);
      setSelectedIndex(0);
      setTimeout(() => inputRef.current?.focus(), 50);
    }
  }, [isOpen]);

  // Search records after a short pause in typing; a newer query discards older answers
  useEffect(() => {
    const q = query.trim();
    if (!isOpen || q.length < 2) {
      setRecords([]);
      setSearching(false);
      return;
    }
    let current = true;
    setSearching(true);
    const timer = window.setTimeout(() => {
      searchRecords(q).then((found) => {
        if (!current) return;
        setRecords(found);
        setSearching(false);
      });
    }, 220);
    return () => {
      current = false;
      window.clearTimeout(timer);
    };
  }, [query, isOpen]);

  const q = query.trim();
  const matchingCommands = q ? COMMANDS.filter((cmd) => cmd.label.toLowerCase().includes(q.toLowerCase())) : COMMANDS;
  const askItem: PaletteItem[] = q
    ? [{ id: "ask", label: `Ask AI: “${q}”`, icon: "sparkles", action: `/?query=${encodeURIComponent(q)}`, type: "Actions" }]
    : [];
  // One flat list in display order, so the arrow keys follow what is on screen
  const items = GROUP_ORDER.flatMap((group) => [...records, ...askItem, ...matchingCommands].filter((i) => i.type === group));

  useEffect(() => {
    setSelectedIndex(0);
  }, [query, records.length]);

  const executeCommand = (item: PaletteItem) => {
    setIsOpen(false);
    router.push(item.action);
  };

  const handleModalKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setSelectedIndex((prev) => (prev < items.length - 1 ? prev + 1 : prev));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setSelectedIndex((prev) => (prev > 0 ? prev - 1 : prev));
    } else if (e.key === "Enter" && items.length > 0) {
      e.preventDefault();
      executeCommand(items[Math.min(selectedIndex, items.length - 1)]);
    }
  };

  if (!isOpen) return null;

  const groups = GROUP_ORDER.filter((g) => items.some((i) => i.type === g));

  return (
    <div className="cmd-backdrop" onClick={() => setIsOpen(false)}>
      <div
        className="cmd-modal"
        role="dialog"
        aria-modal="true"
        aria-label="Command palette"
        onClick={(e) => e.stopPropagation()}
        onKeyDown={handleModalKeyDown}
      >
        <div className="cmd-header">
          <Icon name="search" size={18} />
          <input
            ref={inputRef}
            type="text"
            className="cmd-input"
            placeholder="Search customers, invoices, products, vendors or pages…"
            aria-label="Search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          {searching && <span className="thinking-dots" aria-label="Searching"><i /><i /><i /></span>}
          <button type="button" className="kbd" onClick={() => setIsOpen(false)} aria-label="Close command palette">
            Esc
          </button>
        </div>

        <div className="cmd-body" role="listbox" aria-label="Results">
          {items.length > 0 ? (
            groups.map((group) => (
              <div key={group}>
                <div className="cmd-group-label">{group}</div>
                {items.map((item, idx) =>
                  item.type !== group ? null : (
                    <div
                      key={item.id}
                      role="option"
                      aria-selected={idx === selectedIndex}
                      className={`cmd-item ${idx === selectedIndex ? "selected" : ""}`}
                      onClick={() => executeCommand(item)}
                      onMouseEnter={() => setSelectedIndex(idx)}
                    >
                      <span className="cmd-item-icon"><Icon name={item.icon} size={14} /></span>
                      <span className="cmd-item-label">{item.label}</span>
                      {item.hint && <span className="cmd-item-type">{item.hint}</span>}
                      {idx === selectedIndex && <Icon name="enter" size={14} style={{ color: "var(--text-faint)" }} />}
                    </div>
                  )
                )}
              </div>
            ))
          ) : (
            <div className="cmd-empty">{searching ? "Searching…" : <>No results for &ldquo;{query}&rdquo;</>}</div>
          )}
          {q.length >= 2 && !searching && records.length === 0 && items.length > 0 && (
            <div className="cmd-empty" style={{ padding: "10px 16px 14px" }}>No matching records.</div>
          )}
        </div>
        <div className="cmd-footer">
          <span><span className="kbd">↑</span><span className="kbd">↓</span> Navigate</span>
          <span><span className="kbd">↵</span> Open</span>
          <span style={{ marginLeft: "auto" }}><span className="kbd">Ctrl</span><span className="kbd">K</span> Toggle</span>
        </div>
      </div>
    </div>
  );
}
