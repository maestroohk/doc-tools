"use client";

import { useMemo, useState } from "react";
import { download, usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import JobProgress from "@/components/JobProgress";
import { useJob } from "@/lib/useJob";
import LazyThumb from "@/components/LazyThumb";
import { TileSizeControl, useTileSize } from "@/components/TileSize";
import styles from "./barcodes.module.css";

type FoundCode = { page: number; format: string; text: string; x: number; y: number; w: number; h: number };

/** Lists every barcode and QR code in a PDF, with boxes drawn over the page thumbnails. */
export default function BarcodesTool() {
  const [codes, setCodes] = useState<FoundCode[] | null>(null);
  const job = useJob();
  const busy = job.running;
  const [active, setActive] = useState<number | null>(null);
  const [copied, setCopied] = useState<number | null>(null);
  const preview = usePdfPreview(() => {
    setCodes(null);
    setActive(null);
  });
  const { file, total, thumbs, requestThumb, password, setStatus } = preview;
  const tiles = useTileSize();

  function formData(format: "json" | "csv") {
    const form = new FormData();
    form.append("file", file as File);
    form.append("format", format);
    if (password) form.append("password", password);
    return form;
  }

  async function find() {
    if (!file) return;
    setCodes(null);
    setStatus(null);
    try {
      const response = await job.start(formData("json"), "/api/pdf/barcodes");
      if (!response) {
        setStatus({ kind: "info", text: "Cancelled" });
        return;
      }
      const data = await response.json().catch(() => ({ error: response.statusText }));
      if (!response.ok) throw new Error(data.error);
      const found = data.codes as FoundCode[];
      setCodes(found);
      const pages = new Set(found.map((c) => c.page)).size;
      setStatus(
        found.length
          ? { kind: "ok", text: `Found ${found.length} code${found.length === 1 ? "" : "s"} on ${pages} page${pages === 1 ? "" : "s"}` }
          : { kind: "info", text: "No barcodes or QR codes found" },
      );
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    }
  }

  async function saveCsv() {
    if (!file || busy) return;
    setStatus(null);
    try {
      const name = `${file.name.replace(/\.pdf$/i, "")}-codes.csv`;
      const response = await job.start(formData("csv"), "/api/pdf/barcodes");
      if (!response) {
        setStatus({ kind: "info", text: "Cancelled" });
        return;
      }
      await download(response, name);
      setStatus({ kind: "ok", text: `Saved ${name}` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    }
  }

  async function copy(index: number, value: string) {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(index);
      setTimeout(() => setCopied((current) => (current === index ? null : current)), 1500);
    } catch {
      setStatus({ kind: "error", text: "Could not copy to the clipboard" });
    }
  }

  // After a search, show only the pages that have codes; before it, every page.
  const pageNumbers = useMemo(() => {
    if (codes?.length) return [...new Set(codes.map((c) => c.page))];
    return Array.from({ length: total }, (_, i) => i + 1);
  }, [codes, total]);

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <>
          <div className="toolbar">
            <TileSizeControl size={tiles.size} onChange={tiles.choose} />
            <span className="summary">
              {codes === null
                ? `${total} page${total === 1 ? "" : "s"}`
                : `${codes.length} code${codes.length === 1 ? "" : "s"} found`}
            </span>
            {codes !== null && codes.length > 0 && (
              <button className="link-button" disabled={busy} onClick={saveCsv}>
                Download CSV
              </button>
            )}
            <button className="primary" disabled={busy} onClick={find}>
              {busy ? "Looking…" : "Find codes"}
            </button>
          </div>

          <JobProgress job={job} />

          {codes !== null && codes.length > 0 && (
            <div className={styles.results}>
              <table className={styles.table}>
                <thead>
                  <tr>
                    <th>Page</th>
                    <th>Type</th>
                    <th>Value</th>
                    <th aria-label="Copy" />
                  </tr>
                </thead>
                <tbody>
                  {codes.map((code, i) => (
                    <tr
                      key={i}
                      className={active === i ? styles.active : undefined}
                      onMouseEnter={() => setActive(i)}
                      onMouseLeave={() => setActive(null)}
                    >
                      <td>{code.page}</td>
                      <td>{code.format}</td>
                      <td className={styles.value}>{code.text}</td>
                      <td>
                        <button className={styles.copy} onClick={() => copy(i, code.text)}>
                          {copied === i ? "Copied" : "Copy"}
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <ol className="grid" {...tiles.gridProps}>
            {pageNumbers.map((n) => (
              <li key={n}>
                <div className="page" aria-label={`Page ${n}`}>
                  <LazyThumb src={thumbs[n]} onVisible={() => requestThumb(n)} />
                  {codes?.map((code, i) =>
                    code.page === n ? (
                      <span
                        key={i}
                        className={`${styles.box}${active === i ? ` ${styles.active}` : ""}`}
                        title={code.text}
                        style={{
                          left: `${code.x * 100}%`,
                          top: `${code.y * 100}%`,
                          width: `${code.w * 100}%`,
                          height: `${code.h * 100}%`,
                        }}
                      />
                    ) : null,
                  )}
                  <span className="number">{n}</span>
                </div>
              </li>
            ))}
          </ol>
        </>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
