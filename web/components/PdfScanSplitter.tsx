"use client";

import { useMemo, useState } from "react";
import { fromSpec, toSpec } from "@/lib/pages";
import { download, usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import JobProgress from "@/components/JobProgress";
import { useJob } from "@/lib/useJob";
import LazyThumb from "@/components/LazyThumb";
import { TileSizeControl, useTileSize } from "@/components/TileSize";

type Format = "original" | "jpg" | "png" | "pdf";

const FORMATS: { value: Format; label: string; title: string }[] = [
  {
    value: "original",
    label: "Original scans",
    title: "Copies each page's scanned image out untouched: fastest, exact quality. Pages that aren't a single scan become JPG.",
  },
  { value: "jpg", label: "JPG images", title: "Re-renders each page as a JPG at the chosen resolution" },
  { value: "png", label: "PNG images", title: "Lossless, but slow and large for photo-like scans" },
  { value: "pdf", label: "One PDF per page", title: "Each page as its own PDF, unchanged" },
];

const DPIS = [150, 200, 300, 600];

/** Turns a multi-page (scanned) PDF into one file per page, downloaded as a .zip. */
export default function PdfScanSplitter() {
  const [format, setFormat] = useState<Format>("original");
  const [dpi, setDpi] = useState(300);
  const [included, setIncluded] = useState<Set<number>>(new Set());
  const [specText, setSpecText] = useState("");
  const job = useJob();
  const busy = job.running;
  const preview = usePdfPreview((count) => {
    const all = new Set(Array.from({ length: count }, (_, i) => i + 1));
    setIncluded(all);
    setSpecText(toSpec(all));
  });
  const { file, total, thumbs, requestThumb, password, setStatus } = preview;
  const tiles = useTileSize();

  function update(next: Set<number>) {
    setIncluded(next);
    setSpecText(toSpec(next));
  }

  function toggle(number: number) {
    const next = new Set(included);
    if (next.has(number)) next.delete(number);
    else next.add(number);
    update(next);
  }

  async function save() {
    if (!file || !included.size) return;
    setStatus(null);
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("format", format);
      form.append("dpi", String(dpi));
      form.append("pages", toSpec(included));
      if (password) form.append("password", password);
      const name = `${file.name.replace(/\.pdf$/i, "")}-scans.zip`;
      const response = await job.start(form, "/api/pdf/split");
      if (!response) {
        setStatus({ kind: "info", text: "Cancelled" });
        return;
      }
      await download(response, name);
      setStatus({ kind: "ok", text: `Saved ${name} (${included.size} ${format === "pdf" ? "PDFs" : `${format.toUpperCase()} images`})` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    }
  }

  const pageNumbers = useMemo(() => Array.from({ length: total }, (_, i) => i + 1), [total]);
  const ext = format === "original" ? "jpg" : format;

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <>
          <div className="toolbar">
            <div className="segmented" role="radiogroup" aria-label="Save each page as">
              {FORMATS.map(({ value, label, title }) => (
                <button
                  key={value}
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
            {(format === "jpg" || format === "png") && (
              <label className="spec">
                Resolution
                <select value={dpi} onChange={(event) => setDpi(Number(event.target.value))}>
                  {DPIS.map((value) => (
                    <option key={value} value={value}>
                      {value} DPI
                    </option>
                  ))}
                </select>
              </label>
            )}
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
              {included.size} of {total} pages · click a page to leave it out
            </span>
            <button className="primary" disabled={busy || !included.size} onClick={save}>
              {busy ? "Working…" : `Download ${included.size} ${included.size === 1 ? "file" : "files"} (.zip)`}
            </button>
          </div>

          <JobProgress job={job} />

          <ol className="grid mode-keep" {...tiles.gridProps}>
            {pageNumbers.map((n) => {
              const selected = included.has(n);
              return (
                <li key={n}>
                  <button
                    className={`page${selected ? " selected" : " dropped"}`}
                    aria-pressed={selected}
                    aria-label={`Page ${n}`}
                    onClick={() => toggle(n)}
                  >
                    <LazyThumb src={thumbs[n]} onVisible={() => requestThumb(n)} />
                    <span className="number">{n}</span>
                  </button>
                  <span className="filename">
                    {selected ? `${file?.name.replace(/\.pdf$/i, "")}-p${n}.${ext}` : "skipped"}
                  </span>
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
