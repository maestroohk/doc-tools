"use client";

import { useEffect, useMemo, useState } from "react";
import { fromSpec, toSpec } from "@/lib/pages";
import { download, usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import JobProgress from "@/components/JobProgress";
import { useJob } from "@/lib/useJob";
import LazyThumb from "@/components/LazyThumb";
import { TileSizeControl, useTileSize } from "@/components/TileSize";
import styles from "./clean-scan.module.css";

// Same name as SUMMARY_HEADER in lib/route.ts (server-only module, so not imported here).
const SUMMARY_HEADER = "X-Doctools-Summary";

type Operation = "deskew" | "crop-borders" | "despeckle" | "bw";

const OPERATIONS: { name: Operation; label: string; title: string }[] = [
  { name: "deskew", label: "Straighten", title: "Turn tilted pages so the text lines are level (0.2° to 10°)" },
  { name: "crop-borders", label: "Crop dark edges", title: "Replace black scanner edges and bars with white; the page size stays the same" },
  { name: "despeckle", label: "Remove specks", title: "Remove small isolated dots of dust and noise; dots of i and full stops are kept" },
  { name: "bw", label: "Black and white", title: "Convert to clean black and white text; much smaller files, but photos lose their tones" },
];

type Preview = { url: string; page: number; summary: string };

/** Straightens scanned pages, whitens dark scanner edges and removes specks; shows a before/after preview. */
export default function CleanScanTool() {
  const [chosen, setChosen] = useState<Record<Operation, boolean>>({
    deskew: true,
    "crop-borders": true,
    despeckle: false,
    bw: false,
  });
  const [included, setIncluded] = useState<Set<number>>(new Set());
  const [specText, setSpecText] = useState("");
  const [previewPage, setPreviewPage] = useState(1);
  const [busy, setBusy] = useState<"" | "preview" | "clean">("");
  const [result, setResult] = useState<Preview | null>(null);
  const job = useJob();
  const preview = usePdfPreview((count) => {
    const all = new Set(Array.from({ length: count }, (_, i) => i + 1));
    setIncluded(all);
    setSpecText(toSpec(all));
    setPreviewPage(1);
    setResult(null);
  });
  const { file, total, thumbs, requestThumb, password, setStatus } = preview;
  const tiles = useTileSize();
  const anyChosen = Object.values(chosen).some(Boolean);

  useEffect(() => () => void (result && URL.revokeObjectURL(result.url)), [result]);

  function form(action: "preview" | "clean") {
    const data = new FormData();
    data.append("file", file as File);
    data.append("action", action);
    for (const { name } of OPERATIONS) data.append(name, String(chosen[name]));
    if (action === "preview") data.append("page", String(previewPage));
    else data.append("pages", toSpec(included));
    if (password) data.append("password", password);
    return data;
  }

  async function showPreview() {
    if (!file) return;
    setBusy("preview");
    setStatus({ kind: "info", text: `Cleaning page ${previewPage} for a preview…` });
    try {
      const response = await fetch("/api/pdf/clean-scan", { method: "POST", body: form("preview") });
      if (!response.ok) {
        const { error } = await response.json().catch(() => ({ error: response.statusText }));
        throw new Error(error);
      }
      const summary = decodeURIComponent(response.headers.get(SUMMARY_HEADER) ?? "");
      setResult({ url: URL.createObjectURL(await response.blob()), page: previewPage, summary });
      setStatus(null);
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy("");
    }
  }

  async function clean() {
    if (!file || !included.size) return;
    setBusy("clean");
    setStatus(null);
    try {
      const response = await job.start(form("clean"), "/api/pdf/clean-scan");
      if (!response) {
        setStatus({ kind: "info", text: "Cancelled" });
        return;
      }
      const summary = decodeURIComponent(response.headers.get(SUMMARY_HEADER) ?? "");
      const name = `${file.name.replace(/\.pdf$/i, "")}-clean.pdf`;
      await download(response, name);
      setStatus({ kind: "ok", text: `Saved ${name}${summary ? ` (${summary})` : ""}` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy("");
    }
  }

  const pageNumbers = useMemo(() => Array.from({ length: total }, (_, i) => i + 1), [total]);

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <>
          <div className="toolbar">
            {OPERATIONS.map(({ name, label, title }) => (
              <label key={name} className="spec" title={title}>
                <input
                  type="checkbox"
                  checked={chosen[name]}
                  onChange={(event) => setChosen({ ...chosen, [name]: event.target.checked })}
                />
                {label}
              </label>
            ))}
            <label className="spec">
              Pages
              <input
                value={specText}
                placeholder="e.g. 1-5"
                onChange={(event) => {
                  setSpecText(event.target.value);
                  setIncluded(fromSpec(event.target.value, total));
                }}
              />
            </label>
            <TileSizeControl size={tiles.size} onChange={tiles.choose} />
            <span className="summary">
              {included.size} of {total} pages · click a page to preview it
            </span>
            <button className="link-button" disabled={!!busy || !anyChosen} onClick={showPreview}>
              {busy === "preview" ? "Previewing…" : `Preview page ${previewPage}`}
            </button>
            <button className="primary" disabled={!!busy || !included.size || !anyChosen} onClick={clean}>
              {busy === "clean" ? "Cleaning…" : "Clean PDF"}
            </button>
          </div>

          <JobProgress job={job} />

          {result && (
            <div className="ocr-result">
              <div className="ocr-result-head">
                <strong>
                  Page {result.page}
                  {result.summary ? `: ${result.summary.replace(/^page \d+:\s*/, "")}` : ""}
                </strong>
                <button className="link-button" onClick={() => setResult(null)}>
                  Close
                </button>
              </div>
              <div className={styles.labels}>
                <span>Before</span>
                <span>After</span>
              </div>
              <img className={styles.compare} src={result.url} alt={`Page ${result.page} before and after cleaning`} />
            </div>
          )}

          <ol className="grid mode-keep" {...tiles.gridProps}>
            {pageNumbers.map((n) => {
              const selected = n === previewPage;
              return (
                <li key={n}>
                  <button
                    className={`page${selected ? " selected" : ""}${included.has(n) ? "" : " dropped"}`}
                    aria-pressed={selected}
                    aria-label={`Preview page ${n}`}
                    onClick={() => setPreviewPage(n)}
                  >
                    <LazyThumb src={thumbs[n]} onVisible={() => requestThumb(n)} />
                    <span className="number">{n}</span>
                  </button>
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
