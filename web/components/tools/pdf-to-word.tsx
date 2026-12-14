"use client";

import { useEffect, useState, type ReactNode } from "react";
import { usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import JobProgress from "@/components/JobProgress";
import CopyButton from "@/components/CopyButton";
import { useJob } from "@/lib/useJob";
import styles from "./pdf-to-word.module.css";

type Format = "docx" | "md";
type Ocr = "auto" | "never";
type RunJson = { text: string; b?: boolean; i?: boolean; u?: boolean; link?: string; vert?: "sup" | "sub"; color?: string };
type CellJson = { runs: RunJson[]; colspan: number; merged: boolean };
type BlockJson = {
  type: "heading" | "paragraph" | "list" | "table" | "figure" | "note";
  level?: number | null;
  ordered?: boolean;
  number?: number | null;
  depth?: number;
  align?: "center" | "right";
  runs?: RunJson[];
  rows?: CellJson[][];
  size?: number[];
};
type PageJson = { page: number; ocr: boolean; skipped: boolean; blocks: BlockJson[] };
type Preview = { title: string; markdown: string; text: string; blocks: PageJson[]; ocrPages: number[]; summary: string };
type Result = { url: string; name: string; summary: string; preview: Preview | null };

const FORMATS: { value: Format; label: string; title: string }[] = [
  { value: "docx", label: "Word (.docx)", title: "An editable Word document with headings, formatting, lists, tables, links and pictures" },
  { value: "md", label: "Markdown (.md)", title: "Markdown text; with pictures it comes as a .zip holding the .md and its images" },
];

const OCR_OPTIONS: { value: Ocr; label: string }[] = [
  { value: "auto", label: "Read with OCR automatically" },
  { value: "never", label: "Skip them" },
];

function base64Blob(data: string, type: string): Blob {
  const binary = atob(data);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return new Blob([bytes], { type });
}

function safeLink(url: string): string | null {
  return /^(https?:|mailto:)/i.test(url) ? url : null;
}

function Runs({ runs }: { runs: RunJson[] | undefined }) {
  return (
    <>
      {(runs ?? []).map((run, index) => {
        let node: ReactNode = run.text;
        if (run.vert === "sup") node = <sup>{node}</sup>;
        if (run.vert === "sub") node = <sub>{node}</sub>;
        if (run.u && !run.link) node = <u>{node}</u>;
        if (run.i) node = <em>{node}</em>;
        if (run.b) node = <strong>{node}</strong>;
        const color = run.color && /^[0-9A-F]{6}$/i.test(run.color) ? `#${run.color}` : undefined;
        const href = run.link ? safeLink(run.link) : null;
        if (href) {
          return (
            <a key={index} href={href} target="_blank" rel="noreferrer noopener" title={href}>
              {node}
            </a>
          );
        }
        return (
          <span key={index} style={color ? { color } : undefined}>
            {node}
          </span>
        );
      })}
    </>
  );
}

function BlockView({ block }: { block: BlockJson }) {
  const align = block.align ? styles[block.align] : "";
  switch (block.type) {
    case "heading": {
      const level = block.level ?? 1;
      const className = level === 0 ? styles.title : level === 1 ? styles.h1 : level === 2 ? styles.h2 : styles.h3;
      return (
        <p className={`${className} ${align}`} role="heading" aria-level={Math.min(6, level + 2)}>
          <Runs runs={block.runs} />
        </p>
      );
    }
    case "list":
      return (
        <p className={styles.item} style={{ marginLeft: `${(block.depth ?? 0) * 1.5}em` }}>
          <span className={styles.marker} aria-hidden>
            {block.ordered ? `${block.number ?? 1}.` : "•"}
          </span>
          <span>
            <Runs runs={block.runs} />
          </span>
        </p>
      );
    case "table":
      return (
        <div className={styles.tableWrap}>
          <table className={block.rows && block.rows.length ? styles.table : ""}>
            <tbody>
              {(block.rows ?? []).map((row, r) => (
                <tr key={r}>
                  {row.map((cell, c) => (
                    <td key={c} colSpan={cell.colspan > 1 ? cell.colspan : undefined}>
                      {!cell.merged && <Runs runs={cell.runs} />}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    case "figure":
      return <p className={`${styles.figure} ${align}`}>Picture</p>;
    case "note":
      return (
        <p className={styles.note}>
          <Runs runs={block.runs} />
        </p>
      );
    default:
      return (
        <p className={`${styles.paragraph} ${align}`}>
          <Runs runs={block.runs} />
        </p>
      );
  }
}

/** A PDF to an editable Word document or Markdown, with a preview of the converted text to copy. */
export default function PdfToWordTool() {
  const [format, setFormat] = useState<Format>("docx");
  const [images, setImages] = useState(true);
  const [ocr, setOcr] = useState<Ocr>("auto");
  const [pageBreaks, setPageBreaks] = useState(true);
  const [pages, setPages] = useState("");
  const [result, setResult] = useState<Result | null>(null);
  const job = useJob();
  const busy = job.running;
  const preview = usePdfPreview(() => setResult(null));
  const { file, total, password, setStatus } = preview;

  useEffect(() => () => void (result && URL.revokeObjectURL(result.url)), [result]);

  function save(target: Result | null = result) {
    if (!target) return;
    Object.assign(document.createElement("a"), { href: target.url, download: target.name }).click();
  }

  async function convert() {
    if (!file) return;
    setResult(null);
    setStatus(null);
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("format", format);
      form.append("images", String(images));
      form.append("ocr", ocr);
      form.append("pageBreaks", String(pageBreaks));
      form.append("preview", "true");
      if (pages.trim()) form.append("pages", pages.trim());
      if (password) form.append("password", password);
      const response = await job.start(form, "/api/pdf/to-word");
      if (!response) {
        setStatus({ kind: "info", text: "Cancelled" });
        return;
      }
      const data = await response.json().catch(() => ({ error: response.statusText }));
      if (!response.ok) throw new Error(String(data.error ?? response.statusText));
      const url = URL.createObjectURL(base64Blob(data.data, data.type));
      const next: Result = { url, name: data.name, summary: data.summary, preview: data.preview };
      setResult(next);
      save(next);
      setStatus({ kind: "ok", text: `Saved ${data.name}${data.summary ? ` (${data.summary})` : ""}` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    }
  }

  const extension = result ? result.name.slice(result.name.lastIndexOf(".")) : "";

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {file && total > 0 && (
        <>
          <div className="toolbar">
            <div className="segmented" role="radiogroup" aria-label="Save as">
              {FORMATS.map(({ value, label, title }) => (
                <button
                  key={value}
                  type="button"
                  title={title}
                  role="radio"
                  aria-checked={format === value}
                  className={format === value ? "active" : ""}
                  onClick={() => setFormat(value)}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          <div className="toolbar">
            <label className="spec" title="Pictures in the PDF are placed where they appear, at their size">
              <input type="checkbox" checked={images} onChange={(event) => setImages(event.target.checked)} />
              Include pictures
            </label>
            <label className="spec">
              Scanned pages
              <select value={ocr} onChange={(event) => setOcr(event.target.value as Ocr)}>
                {OCR_OPTIONS.map(({ value, label }) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label className="spec" title="Start each page of the PDF on a new page (Markdown: a line between pages)">
              <input type="checkbox" checked={pageBreaks} onChange={(event) => setPageBreaks(event.target.checked)} />
              Page breaks
            </label>
            <label className="spec">
              Pages
              <input value={pages} placeholder={`all ${total}`} onChange={(event) => setPages(event.target.value)} />
            </label>
            <span className="summary" />
            <button className="primary" disabled={busy} onClick={convert}>
              {busy ? "Converting…" : "Convert"}
            </button>
          </div>

          <p className={styles.hint}>
            Headings, bold and italic text, lists, tables, links and pictures are kept. Pages that are scans (no text
            in the PDF) are read with OCR, which takes a little longer.
          </p>

          <JobProgress job={job} starting="Reading the PDF…" />
        </>
      )}

      <StatusLine preview={preview} />

      {result && (
        <div className={styles.result}>
          <div className={styles.resultHead}>
            <span>
              <strong>Converted text</strong>
              {result.summary && <span className={styles.muted}> · {result.summary}</span>}
            </span>
            <span className={styles.actions}>
              {result.preview && (
                <>
                  <CopyButton text={result.preview.text} label="Copy all text" />
                  <CopyButton text={result.preview.markdown} label="Copy as Markdown" />
                </>
              )}
              <button type="button" className={styles.download} onClick={() => save()}>
                Download {extension}
              </button>
            </span>
          </div>
          {result.preview ? (
            <div className={styles.pages}>
              {result.preview.blocks.map((page) => (
                <section key={page.page} className={styles.page} aria-label={`Page ${page.page}`}>
                  <div className={styles.pageHead}>
                    Page {page.page}
                    {page.ocr && <span className={styles.muted}> · read by OCR</span>}
                    {page.skipped && <span className={styles.muted}> · scanned, left out</span>}
                  </div>
                  {page.blocks.length ? (
                    page.blocks.map((block, index) => <BlockView key={index} block={block} />)
                  ) : (
                    <p className={styles.muted}>No text was found on this page.</p>
                  )}
                </section>
              ))}
            </div>
          ) : (
            <p className={styles.muted}>No preview is available for this file.</p>
          )}
        </div>
      )}
    </section>
  );
}
