"use client";

import { useEffect, useRef, useState, type CSSProperties } from "react";
import { download, usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";

type Entry = { title: string; page: number | null; level: number };
type Row = Entry & { id: number };

const rowStyle: CSSProperties = { display: "flex", gap: 8, alignItems: "center", padding: "4px 0", borderBottom: "1px solid var(--line)" };
const titleStyle: CSSProperties = {
  flex: 1,
  minWidth: 120,
  padding: "6px 10px",
  border: "1px solid var(--line)",
  borderRadius: "var(--radius)",
  background: "var(--surface)",
  color: "var(--ink)",
};
const pageStyle: CSSProperties = { width: 80 };

let nextId = 1;
const withIds = (entries: Entry[]): Row[] => entries.map((entry) => ({ ...entry, id: nextId++ }));

/** Nesting can only go one level deeper than the row above; fix rows after a move or delete. */
function normalise(rows: Row[]): Row[] {
  let previous = -1;
  return rows.map((row) => {
    const level = Math.max(0, Math.min(row.level, previous + 1));
    previous = level;
    return level === row.level ? row : { ...row, level };
  });
}

/** Shows a PDF's bookmarks as an editable outline and saves them back into the PDF. */
export default function BookmarksTool() {
  const [rows, setRows] = useState<Row[]>([]);
  const [busy, setBusy] = useState<"" | "list" | "suggest" | "save">("");
  const [dirty, setDirty] = useState(false);
  const preview = usePdfPreview(() => {
    setRows([]);
    setDirty(false);
  });
  const { file, total, password, setStatus } = preview;
  const latest = useRef<File | null>(null);

  async function call(action: "list" | "suggest", target: File): Promise<Entry[] | null> {
    const form = new FormData();
    form.append("file", target);
    form.append("action", action);
    if (password) form.append("password", password);
    const response = await fetch("/api/pdf/bookmarks", { method: "POST", body: form });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error ?? response.statusText);
    return latest.current === target ? (data as Entry[]) : null;
  }

  useEffect(() => {
    if (!file || !total) return;
    latest.current = file;
    setBusy("list");
    setStatus({ kind: "info", text: "Reading bookmarks…" });
    call("list", file)
      .then((entries) => {
        if (!entries) return;
        setRows(withIds(entries));
        setStatus(entries.length ? null : { kind: "info", text: "This PDF has no bookmarks yet. Add some, or suggest them from headings." });
      })
      .catch((error: Error) => setStatus({ kind: "error", text: error.message }))
      .finally(() => setBusy(""));
    // Runs once per opened file.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [file, total]);

  function update(next: Row[]) {
    setRows(normalise(next));
    setDirty(true);
  }

  function change(index: number, patch: Partial<Entry>) {
    update(rows.map((row, i) => (i === index ? { ...row, ...patch } : row)));
  }

  function move(index: number, by: -1 | 1) {
    const target = index + by;
    if (target < 0 || target >= rows.length) return;
    const next = [...rows];
    [next[index], next[target]] = [next[target], next[index]];
    update(next);
  }

  function add(index: number) {
    const base = rows[index];
    const row: Row = { id: nextId++, title: "", page: base?.page ?? 1, level: base?.level ?? 0 };
    update([...rows.slice(0, index + 1), row, ...rows.slice(index + 1)]);
  }

  async function suggest() {
    if (!file) return;
    if (rows.length && !window.confirm("Replace the current bookmarks with suggestions from the headings?")) return;
    setBusy("suggest");
    setStatus({ kind: "info", text: "Looking for headings…" });
    try {
      const entries = await call("suggest", file);
      if (!entries) return;
      if (!entries.length) {
        setStatus({ kind: "info", text: "No headings found: no text is set in a notably larger font." });
        return;
      }
      update(withIds(entries));
      setStatus({ kind: "ok", text: `Suggested ${entries.length} bookmarks. Check them, then save.` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy("");
    }
  }

  async function save() {
    if (!file) return;
    const empty = rows.findIndex((row) => !row.title.trim());
    if (empty >= 0) {
      setStatus({ kind: "error", text: `Row ${empty + 1}: the title is empty` });
      return;
    }
    const badPage = rows.findIndex((row) => !row.page || row.page < 1 || row.page > total);
    if (badPage >= 0) {
      setStatus({ kind: "error", text: `Row ${badPage + 1}: the page must be between 1 and ${total}` });
      return;
    }
    setBusy("save");
    setStatus({ kind: "info", text: "Saving…" });
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("action", "save");
      form.append("outline", JSON.stringify(rows.map(({ title, page, level }) => ({ title: title.trim(), page, level }))));
      if (password) form.append("password", password);
      const name = `${file.name.replace(/\.pdf$/i, "")}-bookmarks.pdf`;
      await download(await fetch("/api/pdf/bookmarks", { method: "POST", body: form }), name);
      setDirty(false);
      setStatus({ kind: "ok", text: rows.length ? `Saved ${name} (${rows.length} bookmarks)` : `Saved ${name} (bookmarks removed)` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy("");
    }
  }

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && busy !== "list" && (
        <>
          <div className="toolbar">
            <button className="link-button" disabled={!!busy} onClick={suggest}>
              {busy === "suggest" ? "Looking for headings…" : "Suggest from headings"}
            </button>
            <button className="link-button" disabled={!!busy} onClick={() => add(rows.length - 1)}>
              Add bookmark
            </button>
            {rows.length > 0 && (
              <button className="link-button" disabled={!!busy} onClick={() => update([])}>
                Remove all
              </button>
            )}
            <span className="summary">
              {rows.length} bookmark{rows.length === 1 ? "" : "s"}
              {dirty && " · not saved yet"}
            </span>
            <button className="primary" disabled={!!busy} onClick={save}>
              {busy === "save" ? "Saving…" : "Save PDF"}
            </button>
          </div>

          <ol style={{ listStyle: "none", margin: 0, padding: 0 }} aria-label="Bookmarks">
            {rows.map((row, index) => (
              <li key={row.id} style={{ ...rowStyle, paddingLeft: row.level * 28 }}>
                <input
                  style={titleStyle}
                  value={row.title}
                  placeholder="Title"
                  aria-label={`Bookmark ${index + 1} title`}
                  onChange={(event) => change(index, { title: event.target.value })}
                />
                <label className="spec">
                  Page
                  <input
                    type="number"
                    style={pageStyle}
                    min={1}
                    max={total}
                    value={row.page ?? ""}
                    onChange={(event) => change(index, { page: event.target.value ? Number(event.target.value) : null })}
                  />
                </label>
                <span className="file-actions">
                  <button title="Outdent (move one level out)" disabled={row.level === 0} onClick={() => change(index, { level: row.level - 1 })}>
                    ←
                  </button>
                  <button
                    title="Indent (nest under the bookmark above)"
                    disabled={index === 0 || row.level > rows[index - 1].level}
                    onClick={() => change(index, { level: row.level + 1 })}
                  >
                    →
                  </button>
                  <button title="Move up" disabled={index === 0} onClick={() => move(index, -1)}>
                    ↑
                  </button>
                  <button title="Move down" disabled={index === rows.length - 1} onClick={() => move(index, 1)}>
                    ↓
                  </button>
                  <button title="Add a bookmark below" onClick={() => add(index)}>
                    +
                  </button>
                  <button title="Remove" onClick={() => update(rows.filter((_, i) => i !== index))}>
                    ×
                  </button>
                </span>
              </li>
            ))}
          </ol>
        </>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
