"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import MultiFileDropzone from "@/components/MultiFileDropzone";
import { StatusLine } from "@/components/PdfDropzone";
import JobProgress from "@/components/JobProgress";
import { useJob } from "@/lib/useJob";
import LazyThumb from "@/components/LazyThumb";
import { TileSizeControl, useTileSize } from "@/components/TileSize";
import { download, usePdfPreview } from "@/lib/usePdfPreview";
import styles from "./phone-scans.module.css";

// Same name as SUMMARY_HEADER in lib/route.ts (server-only module, so not imported here).
const SUMMARY_HEADER = "X-Doctools-Summary";
const IMAGE_EXT = /\.(jpe?g|png|tiff?|bmp|webp|gif)$/i;

type Size = "auto" | "a4" | "letter" | "legal";
type Mode = "color" | "gray" | "bw";
type Photo = { id: string; file: File; url: string };
type Preview = { url: string; page: number; summary: string };

const SIZES: { value: Size; label: string; title: string }[] = [
  { value: "auto", label: "Auto", title: "The standard size closest to most of the pages; one odd photo does not change it" },
  { value: "a4", label: "A4", title: "Every page A4 (210 x 297 mm)" },
  { value: "letter", label: "Letter", title: "Every page US Letter (8.5 x 11 in)" },
  { value: "legal", label: "Legal", title: "Every page US Legal (8.5 x 14 in)" },
];

const MODES: { value: Mode; label: string; title: string }[] = [
  { value: "color", label: "Colour", title: "Keep the colours of the page" },
  { value: "gray", label: "Grey", title: "Shades of grey" },
  { value: "bw", label: "Black and white", title: "Crisp black text on white; the smallest files, but photos lose their tones" },
];

/** Blurry pages named in a summary such as "...; 2 blurry: pages 1, 3". */
function blurryPages(summary: string): number[] {
  const match = /\d+ blurry: pages? ([\d, ]+)/.exec(summary);
  return match ? match[1].split(",").map((n) => Number(n.trim())).filter(Boolean) : [];
}

function blurryNotice(pages: number[]): string {
  if (!pages.length) return "";
  if (pages.length === 1) return `Page ${pages[0]} looks blurry, retaking it would give a better result.`;
  const list = `${pages.slice(0, -1).join(", ")} and ${pages[pages.length - 1]}`;
  return `Pages ${list} look blurry, retaking them would give a better result.`;
}

/** Fix photos of pages taken with a phone: find the page, flatten it, even out the light and the page sizes. */
export default function PhoneScansTool() {
  const [photos, setPhotos] = useState<Photo[]>([]);
  const [size, setSize] = useState<Size>("auto");
  const [mode, setMode] = useState<Mode>("color");
  const [enhance, setEnhance] = useState(true);
  const [previewPage, setPreviewPage] = useState(1);
  const [busy, setBusy] = useState<"" | "preview" | "fix">("");
  const job = useJob();
  const [result, setResult] = useState<Preview | null>(null);
  const [blurry, setBlurry] = useState<number[]>([]);
  const nextId = useRef(0);
  const urls = useRef<string[]>([]);
  const tiles = useTileSize();
  const pdf = usePdfPreview(() => {
    setPreviewPage(1);
    setResult(null);
    setBlurry([]);
  });
  const { file, total: pdfTotal, thumbs, requestThumb, password, setPassword, needsPassword, open, setStatus } = pdf;
  const usingPdf = !!file && !photos.length;
  const total = usingPdf ? pdfTotal : photos.length;

  useEffect(() => () => urls.current.forEach((url) => URL.revokeObjectURL(url)), []);
  useEffect(() => () => void (result && URL.revokeObjectURL(result.url)), [result]);

  function onFiles(list: FileList) {
    const files = Array.from(list);
    const pdfs = files.filter((f) => /\.pdf$/i.test(f.name) || f.type === "application/pdf");
    const images = files.filter((f) => !pdfs.includes(f) && (f.type.startsWith("image/") || IMAGE_EXT.test(f.name)));
    const others = files.filter((f) => !pdfs.includes(f) && !images.includes(f));
    if (pdfs.length > 1 || (pdfs.length && (images.length || photos.length))) {
      setStatus({ kind: "error", text: "Choose one PDF, or several photos, not both" });
      return;
    }
    setResult(null);
    setBlurry([]);
    if (pdfs.length) {
      void open(pdfs[0]);
      return;
    }
    const added = images.map((image) => {
      const url = URL.createObjectURL(image);
      urls.current.push(url);
      return { id: `photo-${nextId.current++}`, file: image, url };
    });
    setPhotos((current) => [...current, ...added]);
    setStatus(others.length ? { kind: "error", text: `Skipped (not photos): ${others.map((f) => f.name).join(", ")}` } : null);
  }

  function clear() {
    photos.forEach((p) => URL.revokeObjectURL(p.url));
    setPhotos([]);
    setResult(null);
    setBlurry([]);
    setPreviewPage(1);
    setStatus(null);
  }

  function form(action: "preview" | "fix", page?: number) {
    const data = new FormData();
    if (usingPdf) {
      data.append("file", file as File);
      if (password) data.append("password", password);
    } else {
      photos.forEach((p, i) => data.append(`image${i}`, p.file));
      data.append("name", photos[0].file.name.replace(/\.[^.]+$/, "") || "photos");
    }
    data.append("action", action);
    data.append("size", size);
    data.append("mode", mode);
    data.append("enhance", String(enhance));
    if (page) data.append("page", String(page));
    return data;
  }

  async function showPreview(page: number) {
    if (!total || busy === "fix") return;
    setPreviewPage(page);
    setBusy("preview");
    setStatus({ kind: "info", text: `Fixing page ${page} for a preview…` });
    try {
      const response = await fetch("/api/pdf/phone-scans", { method: "POST", body: form("preview", page) });
      if (!response.ok) {
        const { error } = await response.json().catch(() => ({ error: response.statusText }));
        throw new Error(error);
      }
      const summary = decodeURIComponent(response.headers.get(SUMMARY_HEADER) ?? "");
      setResult({ url: URL.createObjectURL(await response.blob()), page, summary });
      setStatus(null);
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy("");
    }
  }

  // Keep an open preview in step with the options.
  const shown = useRef<number | null>(null);
  shown.current = result?.page ?? null;
  useEffect(() => {
    if (shown.current !== null) void showPreview(shown.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [size, mode, enhance]);

  async function fix() {
    if (!total) return;
    setBusy("fix");
    setBlurry([]);
    setStatus(null);
    try {
      const response = await job.start(form("fix"), "/api/pdf/phone-scans");
      if (!response) {
        setStatus({ kind: "info", text: "Cancelled" });
        return;
      }
      const summary = decodeURIComponent(response.headers.get(SUMMARY_HEADER) ?? "");
      const stem = usingPdf ? (file as File).name.replace(/\.pdf$/i, "") : photos[0].file.name.replace(/\.[^.]+$/, "") || "photos";
      const name = `${stem}-fixed.pdf`;
      await download(response, name);
      setStatus({ kind: "ok", text: `Saved ${name}${summary ? ` (${summary})` : ""}` });
      setBlurry(blurryPages(summary));
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy("");
    }
  }

  const pageNumbers = useMemo(() => Array.from({ length: total }, (_, i) => i + 1), [total]);
  const previewNote = result ? result.summary.replace(/^page \d+:\s*/, "") : "";
  const previewBlurry = previewNote.includes("blurry");

  return (
    <section className="picker">
      <MultiFileDropzone
        onFiles={onFiles}
        accept="application/pdf,.pdf,image/*"
        label={photos.length ? "photos" : "a PDF or photos"}
        compact={total > 0}
      />

      {needsPassword && file && !photos.length && (
        <form
          className="password"
          onSubmit={(event) => {
            event.preventDefault();
            void open(file, password);
          }}
        >
          <label htmlFor="phone-password">Password</label>
          <input id="phone-password" type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoFocus />
          <button type="submit">Open</button>
        </form>
      )}

      {total > 0 && (
        <>
          <div className="toolbar">
            <div className="segmented" role="radiogroup" aria-label="Page size">
              {SIZES.map(({ value, label, title }) => (
                <button
                  key={value}
                  type="button"
                  title={title}
                  role="radio"
                  aria-checked={size === value}
                  className={size === value ? "active" : ""}
                  onClick={() => setSize(value)}
                >
                  {label}
                </button>
              ))}
            </div>
            <div className="segmented" role="radiogroup" aria-label="Colour">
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
            <label className="spec" title="Remove shadows and uneven light, and make the paper white">
              <input type="checkbox" checked={enhance} onChange={(event) => setEnhance(event.target.checked)} />
              Even out lighting
            </label>
            <TileSizeControl size={tiles.size} onChange={tiles.choose} />
            <span className="summary">
              {usingPdf ? file?.name : `${photos.length} photo${photos.length === 1 ? "" : "s"}`} · {total} page
              {total === 1 ? "" : "s"} · click a page to preview it
            </span>
            {!usingPdf && (
              <button type="button" className="link-button" onClick={clear}>
                Clear all
              </button>
            )}
            <button className="primary" disabled={!!busy} onClick={fix}>
              {busy === "fix" ? "Fixing…" : "Fix pages"}
            </button>
          </div>

          <JobProgress job={job} />

          {blurry.length > 0 && (
            <div className="notice">
              <p>{blurryNotice(blurry)}</p>
            </div>
          )}

          {result && (
            <div className="ocr-result">
              <div className="ocr-result-head">
                <strong>
                  Page {result.page}
                  {previewNote && !previewBlurry ? `: ${previewNote}` : ""}
                </strong>
                <button className="link-button" onClick={() => setResult(null)}>
                  Close
                </button>
              </div>
              {previewBlurry && <p className={styles.hint}>{blurryNotice([result.page])}</p>}
              <div className={styles.labels}>
                <span>Photo</span>
                <span>Fixed page</span>
              </div>
              <img className={styles.compare} src={result.url} alt={`Page ${result.page}: the photo and the fixed page`} />
            </div>
          )}

          <ol className="grid mode-keep" {...tiles.gridProps}>
            {pageNumbers.map((n) => {
              const selected = !!result && n === previewPage;
              const thumb = usingPdf ? thumbs[n] : photos[n - 1]?.url;
              return (
                <li key={usingPdf ? n : photos[n - 1].id}>
                  <button
                    className={`page${selected ? " selected" : ""}`}
                    aria-pressed={selected}
                    aria-label={`Preview page ${n}`}
                    title={usingPdf ? `Page ${n}` : photos[n - 1].file.name}
                    disabled={busy === "fix"}
                    onClick={() => void showPreview(n)}
                  >
                    <LazyThumb src={thumb} onVisible={() => usingPdf && requestThumb(n)} />
                    <span className="number">{busy === "preview" && n === previewPage ? "…" : n}</span>
                  </button>
                </li>
              );
            })}
          </ol>
        </>
      )}

      <StatusLine preview={pdf} />
    </section>
  );
}
