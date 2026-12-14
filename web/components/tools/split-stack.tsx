"use client";

import { useMemo, useState } from "react";
import { download, usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import JobProgress from "@/components/JobProgress";
import { useJob } from "@/lib/useJob";
import LazyThumb from "@/components/LazyThumb";
import { TileSizeControl, useTileSize } from "@/components/TileSize";
import styles from "./split-stack.module.css";

type At = "blank" | "code";
type StackPart = { name: string; pages: number[]; ranges: string; separator: number | null; code: string | null };
type StackPlan = { pages: number; separators: number[]; parts: StackPart[] };

const MODES: { value: At; label: string; title: string }[] = [
  { value: "blank", label: "Blank pages", title: "A blank sheet between documents starts a new one" },
  { value: "code", label: "Barcode / QR cover sheets", title: "A page with a barcode or QR code starts a new document" },
];

const stripPdf = (name: string) => name.replace(/\.pdf$/i, "");

/** Separates one long scan of many documents at blank pages or barcode / QR cover sheets. */
export default function SplitStackTool() {
  const [at, setAt] = useState<At>("blank");
  const [pattern, setPattern] = useState("");
  const [keep, setKeep] = useState(false);
  const [nameFromCode, setNameFromCode] = useState(true);
  const [plan, setPlan] = useState<StackPlan | null>(null);
  const [names, setNames] = useState<string[]>([]);
  const job = useJob();
  const busy = job.running;
  const preview = usePdfPreview(() => setPlan(null));
  const { file, total, thumbs, requestThumb, password, setStatus } = preview;
  const tiles = useTileSize();

  function options(action: "plan" | "split") {
    const form = new FormData();
    form.append("file", file as File);
    form.append("action", action);
    form.append("at", at);
    if (at === "code" && pattern.trim()) form.append("pattern", pattern.trim());
    if (at === "code") form.append("nameFromCode", String(nameFromCode));
    form.append("keepSeparators", String(keep));
    if (password) form.append("password", password);
    return form;
  }

  // Any option change makes the current plan stale.
  function change<T>(set: (value: T) => void) {
    return (value: T) => {
      set(value);
      setPlan(null);
    };
  }

  async function detect() {
    if (!file) return;
    setPlan(null);
    setStatus(null);
    try {
      const response = await job.start(options("plan"), "/api/pdf/split-stack");
      if (!response) {
        setStatus({ kind: "info", text: "Cancelled" });
        return;
      }
      const data = await response.json().catch(() => ({ error: response.statusText }));
      if (!response.ok) throw new Error(data.error);
      const next = data as StackPlan;
      setPlan(next);
      setNames(next.parts.map((part) => stripPdf(part.name)));
      setStatus({
        kind: "ok",
        text: `${next.parts.length} document${next.parts.length === 1 ? "" : "s"} found, ${next.separators.length} separator page${next.separators.length === 1 ? "" : "s"}`,
      });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    }
  }

  async function save() {
    if (!file || !plan) return;
    setStatus(null);
    try {
      const form = options("split");
      form.append("names", JSON.stringify(names.map((name, i) => name.trim() || stripPdf(plan.parts[i].name))));
      const zipName = `${file.name.replace(/\.pdf$/i, "")}-documents.zip`;
      const response = await job.start(form, "/api/pdf/split-stack");
      if (!response) {
        setStatus({ kind: "info", text: "Cancelled" });
        return;
      }
      await download(response, zipName);
      setStatus({ kind: "ok", text: `Saved ${zipName} (${plan.parts.length} documents)` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    }
  }

  const pageNumbers = useMemo(() => Array.from({ length: total }, (_, i) => i + 1), [total]);
  // Which document each page ends up in (for the captions under the thumbnails).
  const owner = useMemo(() => {
    const map = new Map<number, number>();
    plan?.parts.forEach((part, i) => part.pages.forEach((n) => map.set(n, i)));
    return map;
  }, [plan]);
  const separators = useMemo(() => new Set(plan?.separators ?? []), [plan]);

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <>
          <div className="toolbar">
            <div className="segmented" role="radiogroup" aria-label="Documents are separated by">
              {MODES.map(({ value, label, title }) => (
                <button
                  key={value}
                  title={title}
                  role="radio"
                  aria-checked={at === value}
                  className={at === value ? "active" : ""}
                  onClick={() => change(setAt)(value)}
                >
                  {label}
                </button>
              ))}
            </div>
            {at === "code" && (
              <>
                <label className="spec" title="Optional regular expression; only codes whose text matches start a new document">
                  Code matches
                  <input value={pattern} placeholder="any code" onChange={(e) => change(setPattern)(e.target.value)} />
                </label>
                <label className="spec">
                  <input type="checkbox" checked={nameFromCode} onChange={(e) => change(setNameFromCode)(e.target.checked)} />
                  Name files from the code
                </label>
              </>
            )}
            <label className="spec" title="Keep each separator page as the first page of the document after it">
              <input type="checkbox" checked={keep} onChange={(e) => change(setKeep)(e.target.checked)} />
              Keep separator pages
            </label>
            <TileSizeControl size={tiles.size} onChange={tiles.choose} />
            <span className="summary">
              {plan ? `${plan.parts.length} documents from ${plan.pages} pages` : `${total} pages`}
            </span>
            {plan ? (
              <button className="primary" disabled={busy || !plan.parts.length} onClick={save}>
                {busy ? "Working…" : `Download ${plan.parts.length} PDFs (.zip)`}
              </button>
            ) : (
              <button className="primary" disabled={busy} onClick={detect}>
                {busy ? "Detecting…" : "Detect"}
              </button>
            )}
          </div>

          <JobProgress job={job} />

          {plan && (
            <ol className={styles.parts}>
              {plan.parts.map((part, i) => (
                <li key={i} className={styles.part}>
                  <div className={`page ${styles.thumb}`}>
                    <LazyThumb src={thumbs[part.pages[0]]} onVisible={() => requestThumb(part.pages[0])} />
                  </div>
                  <div>
                    <label className={styles.name}>
                      <input
                        value={names[i] ?? ""}
                        aria-label={`Name of document ${i + 1}`}
                        onChange={(e) => setNames((current) => current.map((n, j) => (j === i ? e.target.value : n)))}
                      />
                      <span className={styles.ext}>.pdf</span>
                    </label>
                    <div className={styles.meta}>
                      {part.pages.length} page{part.pages.length === 1 ? "" : "s"} · pages {part.ranges}
                      {part.separator ? ` · after separator on page ${part.separator}` : ""}
                      {part.code ? ` · code "${part.code}"` : ""}
                    </div>
                  </div>
                </li>
              ))}
            </ol>
          )}

          <ol className="grid" {...tiles.gridProps}>
            {pageNumbers.map((n) => {
              const isSeparator = separators.has(n);
              const part = owner.get(n);
              return (
                <li key={n}>
                  <div className={`page${isSeparator && part === undefined ? ` ${styles.separator}` : ""}`} aria-label={`Page ${n}`}>
                    <LazyThumb src={thumbs[n]} onVisible={() => requestThumb(n)} />
                    <span className="number">{n}</span>
                  </div>
                  {plan && (
                    <span className="filename">
                      {isSeparator && part === undefined
                        ? "separator, dropped"
                        : part !== undefined
                          ? `${isSeparator ? "separator · " : ""}${names[part] || stripPdf(plan.parts[part].name)}.pdf`
                          : "not saved"}
                    </span>
                  )}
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
