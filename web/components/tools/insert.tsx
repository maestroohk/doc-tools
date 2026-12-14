"use client";

import { useState } from "react";
import LazyThumb from "@/components/LazyThumb";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import { TileSizeControl, useTileSize } from "@/components/TileSize";
import { download, usePdfPreview } from "@/lib/usePdfPreview";
import styles from "./insert.module.css";

type Mode = "blank" | "from" | "duplicate";
type Item = { key: string; kind: "page" | "copy" | "blank" | "other"; page: number };

const MODES: { value: Mode; label: string }[] = [
  { value: "blank", label: "Blank pages" },
  { value: "from", label: "Pages from another PDF" },
  { value: "duplicate", label: "Duplicate pages" },
];

/** Pages in the order given ("4,2-3", "5-" to the end), or null if invalid. Empty means all. */
function parsePages(spec: string, total: number): number[] | null {
  if (!spec.trim()) return Array.from({ length: total }, (_, i) => i + 1);
  const pages: number[] = [];
  for (const piece of spec.replace(/\s/g, "").split(",")) {
    if (!piece) continue;
    const match = /^(\d*)(-?)(\d*)$/.exec(piece);
    if (!match || (!match[1] && !match[3])) return null;
    const start = match[1] ? Number(match[1]) : 1;
    const end = match[2] ? (match[3] ? Number(match[3]) : total) : start;
    if (start < 1 || end > total || start > end) return null;
    for (let n = start; n <= end; n++) pages.push(n);
  }
  return pages.length ? pages : null;
}

/** Closed ranges for the server: [1,2,3,5] -> "1-3,5" (order kept). */
function toSpec(pages: number[]): string {
  const parts: string[] = [];
  for (let i = 0; i < pages.length; i++) {
    const start = pages[i];
    while (pages[i + 1] === pages[i] + 1) i++;
    parts.push(start === pages[i] ? `${start}` : `${start}-${pages[i]}`);
  }
  return parts.join(",");
}

const CAPTIONS: Record<Item["kind"], (n: number) => string> = {
  page: (n) => `p ${n}`,
  copy: (n) => `copy of p ${n}`,
  blank: () => "blank",
  other: (n) => `other p ${n}`,
};

/** Insert blank pages or pages from another PDF at any position, or duplicate pages. */
export default function InsertTool() {
  const [mode, setMode] = useState<Mode>("blank");
  const [at, setAt] = useState(0);
  const [count, setCount] = useState("1");
  const [fromPages, setFromPages] = useState("");
  const [duplicates, setDuplicates] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState(false);
  const preview = usePdfPreview((total) => {
    setAt(total);
    setDuplicates(new Set());
  });
  const other = usePdfPreview(() => setFromPages(""));
  const { file, total, thumbs, requestThumb, password, setStatus } = preview;
  const tiles = useTileSize();

  const position = Number.isFinite(at) ? Math.max(0, Math.min(total, Math.round(at))) : total;
  const blanks = Number(count);
  const otherPages = other.total ? parsePages(fromPages, other.total) : null;

  let problem = "";
  let added: Item[] = [];
  if (mode === "blank") {
    if (!Number.isInteger(blanks) || blanks < 1 || blanks > 1000) problem = "Number of blank pages must be between 1 and 1000";
    else added = Array.from({ length: blanks }, (_, i) => ({ key: `b${i}`, kind: "blank", page: 0 }));
  } else if (mode === "from") {
    if (!other.file) problem = "Choose the PDF to take pages from";
    else if (!other.total) problem = other.needsPassword ? "Enter the password of the other PDF" : "Reading the other PDF…";
    else if (!otherPages) problem = `Pages of the other PDF must be within 1–${other.total}`;
    else added = otherPages.map((n, i) => ({ key: `o${i}`, kind: "other", page: n }));
  } else if (!duplicates.size) {
    problem = "Click the pages to duplicate";
  }

  const result: Item[] = [];
  for (let n = 0; n <= total; n++) {
    if (n) result.push({ key: `p${n}`, kind: "page", page: n });
    if (mode === "duplicate" && duplicates.has(n)) result.push({ key: `c${n}`, kind: "copy", page: n });
    if (mode !== "duplicate" && n === position) result.push(...added);
  }

  function toggle(n: number) {
    const next = new Set(duplicates);
    if (next.has(n)) next.delete(n);
    else next.add(n);
    setDuplicates(next);
  }

  async function save() {
    if (!file || problem) return;
    setBusy(true);
    setStatus({ kind: "info", text: "Saving…" });
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("mode", mode);
      if (password) form.append("password", password);
      if (mode !== "duplicate") form.append("at", position === total ? "end" : String(position));
      if (mode === "blank") form.append("count", String(blanks));
      if (mode === "from" && other.file && otherPages) {
        form.append("other", other.file);
        form.append("fromPages", toSpec(otherPages));
        if (other.password) form.append("otherPassword", other.password);
      }
      if (mode === "duplicate") form.append("pages", toSpec([...duplicates].sort((a, b) => a - b)));
      const name = `${file.name.replace(/\.pdf$/i, "")}-inserted.pdf`;
      await download(await fetch("/api/pdf/insert", { method: "POST", body: form }), name);
      setStatus({ kind: "ok", text: `Saved ${name} (${result.length} pages)` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  const where = position === 0 ? "before page 1" : position === total ? "after the last page" : `after page ${position}`;

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <>
          <div className="toolbar">
            <div className="segmented" role="radiogroup" aria-label="Insert">
              {MODES.map(({ value, label }) => (
                <button
                  key={value}
                  type="button"
                  role="radio"
                  aria-checked={mode === value}
                  className={mode === value ? "active" : ""}
                  onClick={() => setMode(value)}
                >
                  {label}
                </button>
              ))}
            </div>
            <span className="summary">
              {problem ? (
                <span className={mode === "duplicate" ? "" : "error-text"}>{problem}</span>
              ) : mode === "duplicate" ? (
                `${duplicates.size} page${duplicates.size === 1 ? "" : "s"} duplicated · ${result.length} pages in all`
              ) : (
                `${added.length} page${added.length === 1 ? "" : "s"} ${where} · ${result.length} pages in all`
              )}
            </span>
            <button className="primary" disabled={busy || !!problem} onClick={save}>
              {busy ? "Saving…" : "Save PDF"}
            </button>
          </div>

          {mode === "from" && (
            <div className={styles.second}>
              <PdfDropzone preview={other} />
              <StatusLine preview={other} />
            </div>
          )}

          <div className={styles.options}>
            {mode === "blank" && (
              <label className="spec">
                Blank pages
                <input type="number" min={1} max={1000} value={count} onChange={(event) => setCount(event.target.value)} />
              </label>
            )}
            {mode === "from" && other.total > 0 && (
              <label className="spec">
                Pages to insert
                <input value={fromPages} placeholder={`All (1-${other.total})`} onChange={(event) => setFromPages(event.target.value)} />
              </label>
            )}
            {mode !== "duplicate" ? (
              <>
                <label className="spec">
                  Insert after page
                  <input
                    type="number"
                    min={0}
                    max={total}
                    value={at}
                    title="0 inserts before page 1"
                    onChange={(event) => setAt(Number(event.target.value))}
                  />
                </label>
                <button type="button" onClick={() => setAt(0)} aria-pressed={position === 0}>
                  Start
                </button>
                <button type="button" onClick={() => setAt(total)} aria-pressed={position === total}>
                  End
                </button>
              </>
            ) : (
              <span className="summary">Each page you click is copied right after itself.</span>
            )}
            <TileSizeControl size={tiles.size} onChange={tiles.choose} />
          </div>

          <h2 className={styles.heading}>Resulting page order</h2>
          <ol className="grid" {...tiles.gridProps}>
            {result.map((item, index) => {
              const isNew = item.kind !== "page";
              const thumb =
                item.kind === "blank" ? (
                  <span className={styles.blank} />
                ) : item.kind === "other" ? (
                  <LazyThumb src={other.thumbs[item.page]} onVisible={() => other.requestThumb(item.page)} />
                ) : (
                  <LazyThumb src={thumbs[item.page]} onVisible={() => requestThumb(item.page)} />
                );
              const caption = CAPTIONS[item.kind](item.page);
              return (
                <li key={item.key}>
                  {mode === "duplicate" && item.kind === "page" ? (
                    <button
                      type="button"
                      className={`page${duplicates.has(item.page) ? " selected" : ""}`}
                      aria-pressed={duplicates.has(item.page)}
                      aria-label={`Duplicate page ${item.page}`}
                      onClick={() => toggle(item.page)}
                    >
                      {thumb}
                      <span className="number">{index + 1}</span>
                    </button>
                  ) : (
                    <div className={`page${isNew ? ` ${styles.added}` : ""}`} aria-label={`${caption}, position ${index + 1}`}>
                      {thumb}
                      <span className="number">{index + 1}</span>
                    </div>
                  )}
                  <span className="caption">{caption}</span>
                </li>
              );
            })}
          </ol>
        </>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
