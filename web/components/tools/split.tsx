"use client";

import { useEffect, useState } from "react";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import { download, usePdfPreview } from "@/lib/usePdfPreview";
import styles from "./split.module.css";

type Mode = "every" | "ranges" | "bookmarks";
type Part = { name: string; first: number; last: number; count: number };

const MODES: { value: Mode; label: string; title: string }[] = [
  { value: "every", label: "Every N pages", title: "Parts of the same length" },
  { value: "ranges", label: "Custom ranges", title: "You choose the pages of each part" },
  { value: "bookmarks", label: "At bookmarks", title: "One part per chapter, named after its bookmark" },
];

/** Pages of one part, in the order given ("1-3", "4,6", "9-" to the end), or null if invalid. */
function parsePart(spec: string, total: number): number[] | null {
  const pages: number[] = [];
  for (const piece of spec.replace(/\s/g, "").split(",")) {
    if (!piece) continue;
    const match = /^(\d+)(-(\d*))?$/.exec(piece);
    if (!match) return null;
    const start = Number(match[1]);
    const end = match[2] ? (match[3] ? Number(match[3]) : total) : start;
    if (start < 1 || end > total || start > end) return null;
    for (let n = start; n <= end; n++) pages.push(n);
  }
  return pages.length ? pages : null;
}

const stemOf = (name: string) => name.replace(/\.pdf$/i, "").replace(/[\\/:*?"<>|]/g, "_") || "document";

/** Name the built-in split gives a part: "<stem>-p<first>-<last>.pdf". */
function rangePart(stem: string, pages: number[]): Part {
  const first = pages[0];
  const last = pages[pages.length - 1];
  return { name: `${stem}-p${pages.length === 1 ? first : `${first}-${last}`}.pdf`, first, last, count: pages.length };
}

const pagesLabel = (part: Part) =>
  part.count === 1 ? `page ${part.first}` : `${part.count} pages (${part.first}–${part.last})`;

/** Split one PDF into several files, downloaded together as a .zip. */
export default function SplitTool() {
  const [mode, setMode] = useState<Mode>("every");
  const [every, setEvery] = useState("1");
  const [rows, setRows] = useState<string[]>([""]);
  const [spec, setSpec] = useState("");
  const [level, setLevel] = useState(1);
  const [marks, setMarks] = useState<{ parts: Part[] } | { error: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const preview = usePdfPreview((count) => {
    const half = Math.ceil(count / 2);
    const initial = count > 1 ? [`1-${half}`, `${half + 1}-`] : ["1"];
    setRows(initial);
    setSpec(initial.join(";"));
  });
  const { file, total, password, setStatus } = preview;
  const stem = file ? stemOf(file.name) : "document";

  // Bookmark parts come from the same code that makes the files, so names match exactly.
  useEffect(() => {
    if (mode !== "bookmarks" || !file || !total) return;
    let cancelled = false;
    setMarks(null);
    const form = new FormData();
    form.append("file", file);
    form.append("mode", "bookmarks");
    form.append("level", String(level));
    form.append("list", "1");
    if (password) form.append("password", password);
    fetch("/api/pdf/split-parts", { method: "POST", body: form })
      .then(async (response) => {
        const body = await response.json().catch(() => ({ error: response.statusText }));
        if (cancelled) return;
        if (!response.ok) setMarks({ error: body.error ?? "Could not read the bookmarks" });
        else
          setMarks({
            parts: (body.parts as { name: string; first: number; last: number }[]).map((p) => ({ ...p, count: p.last - p.first + 1 })),
          });
      })
      .catch((error: Error) => !cancelled && setMarks({ error: error.message }));
    return () => {
      cancelled = true;
    };
  }, [mode, file, total, password, level]);

  function editRows(next: string[]) {
    setRows(next);
    setSpec(next.join(";"));
  }

  let parts: Part[] = [];
  let problem = "";
  if (total) {
    if (mode === "every") {
      const n = Number(every);
      if (!Number.isInteger(n) || n < 1) problem = "Pages per part must be a whole number of 1 or more";
      else
        for (let start = 1; start <= total; start += n)
          parts.push(rangePart(stem, Array.from({ length: Math.min(n, total - start + 1) }, (_, i) => start + i)));
    } else if (mode === "ranges") {
      const parsed = rows.map((row) => parsePart(row, total));
      const bad = parsed.findIndex((pages) => !pages);
      if (bad >= 0) problem = `Range ${bad + 1} is not valid; use pages within 1–${total}, e.g. 1-3, 4,6 or 9-`;
      else parts = parsed.map((pages) => rangePart(stem, pages!));
    } else if (!marks) {
      problem = "Reading bookmarks…";
    } else if ("error" in marks) {
      problem = marks.error;
    } else {
      parts = marks.parts;
    }
  }

  async function save() {
    if (!file || !parts.length || problem) return;
    setBusy(true);
    setStatus({ kind: "info", text: `Creating ${parts.length} PDFs…` });
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("mode", mode);
      if (mode === "every") form.append("every", every);
      if (mode === "ranges") form.append("ranges", rows.map((row) => row.replace(/\s/g, "")).join(";"));
      if (mode === "bookmarks") form.append("level", String(level));
      if (password) form.append("password", password);
      const name = `${stem}-split.zip`;
      await download(await fetch("/api/pdf/split-parts", { method: "POST", body: form }), name);
      setStatus({ kind: "ok", text: `Saved ${name} (${parts.length} PDFs)` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <>
          <div className="toolbar">
            <div className="segmented" role="radiogroup" aria-label="Split">
              {MODES.map(({ value, label, title }) => (
                <button
                  key={value}
                  type="button"
                  title={title}
                  role="radio"
                  aria-checked={mode === value}
                  className={mode === value ? "active" : ""}
                  onClick={() => setMode(value)}
                >
                  {label}
                </button>
              ))}
            </div>
            {mode === "every" && (
              <label className="spec">
                Pages per part
                <input type="number" min={1} max={total} value={every} onChange={(event) => setEvery(event.target.value)} />
              </label>
            )}
            {mode === "ranges" && (
              <label className="spec">
                Ranges
                <input
                  value={spec}
                  placeholder="e.g. 1-3;4-8;9-"
                  onChange={(event) => {
                    setSpec(event.target.value);
                    setRows(event.target.value.split(";").map((row) => row.trim()));
                  }}
                />
              </label>
            )}
            {mode === "bookmarks" && (
              <label className="spec">
                Bookmark level
                <select value={level} onChange={(event) => setLevel(Number(event.target.value))}>
                  <option value={1}>Top level only</option>
                  <option value={2}>Down to level 2</option>
                  <option value={3}>Down to level 3</option>
                </select>
              </label>
            )}
            <span className="summary">
              {problem ? <span className={marks === null && mode === "bookmarks" ? "" : "error-text"}>{problem}</span> : `${parts.length} part${parts.length === 1 ? "" : "s"} from ${total} pages`}
            </span>
            <button className="primary" disabled={busy || !parts.length || !!problem} onClick={save}>
              {busy ? "Working…" : `Download ${parts.length || ""} ${parts.length === 1 ? "file" : "files"} (.zip)`}
            </button>
          </div>

          {mode === "ranges" && (
            <>
              <ol className={styles.rows}>
                {rows.map((row, index) => (
                  <li key={index}>
                    <span className={styles.rowLabel}>Part {index + 1}</span>
                    <input
                      value={row}
                      aria-label={`Pages of part ${index + 1}`}
                      placeholder="e.g. 4-8"
                      onChange={(event) => editRows(rows.map((r, i) => (i === index ? event.target.value : r)))}
                    />
                    <button
                      type="button"
                      aria-label={`Remove part ${index + 1}`}
                      disabled={rows.length === 1}
                      onClick={() => editRows(rows.filter((_, i) => i !== index))}
                    >
                      Remove
                    </button>
                  </li>
                ))}
              </ol>
              <button
                type="button"
                className={styles.add}
                onClick={() => {
                  const last = parsePart(rows[rows.length - 1] ?? "", total);
                  const next = last ? Math.max(...last) + 1 : 1;
                  editRows([...rows, next <= total ? `${next}-` : ""]);
                }}
              >
                Add range
              </button>
            </>
          )}

          {parts.length > 0 && !problem && (
            <>
              <h2 className={styles.heading}>Files in the .zip</h2>
              <ol className={styles.parts}>
                {parts.map((part, index) => (
                  <li key={`${index}-${part.name}`}>
                    <span className={styles.partName} title={part.name}>
                      {part.name}
                    </span>
                    <span className={styles.partPages}>{pagesLabel(part)}</span>
                  </li>
                ))}
              </ol>
            </>
          )}
        </>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
