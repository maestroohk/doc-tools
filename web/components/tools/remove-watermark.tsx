"use client";

import { useEffect, useRef, useState } from "react";
import { loadPdf, usePdfPreview } from "@/lib/usePdfPreview";
import { ThumbSource } from "@/lib/thumbs";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import LazyThumb from "@/components/LazyThumb";
import { PagesField, cleanSpec, outputName } from "./edit-shared";
import styles from "./remove-watermark.module.css";

type Hits = { count: number; pages: number[]; samples: string[] };
type Scan = {
  pages: number;
  total: number;
  annotations: Hits;
  tagged: Hits;
  layers: Hits & { names: string[] };
  text: Hits;
};

const SUMMARY_HEADER = "X-Doctools-Summary";

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** "page 2" / "pages 1-6" / "pages 1, 3-4". */
function where(pages: number[]): string {
  const parts: [number, number][] = [];
  for (const n of pages) {
    const last = parts[parts.length - 1];
    if (last && last[1] === n - 1) last[1] = n;
    else parts.push([n, n]);
  }
  const text = parts.map(([a, b]) => (a === b ? `${a}` : `${a}-${b}`)).join(", ");
  return `${pages.length === 1 ? "page" : "pages"} ${text}`;
}

/** One short line per kind of watermark found. */
function linesOf(scan: Scan): string[] {
  const lines: string[] = [];
  const samples = (hits: Hits) => {
    const words = hits.samples.filter((s) => s !== "image or drawing");
    if (words.length) return `: ${words.join(", ")}`;
    return hits.samples.length ? " (an image or drawing)" : "";
  };
  if (scan.tagged.count) lines.push(`Tagged watermark on ${where(scan.tagged.pages)}${samples(scan.tagged)}`);
  if (scan.annotations.count) lines.push(`Watermark annotation on ${where(scan.annotations.pages)}${samples(scan.annotations)}`);
  if (scan.layers.count) {
    const names = scan.layers.names.map((name) => `'${name}'`).join(", ");
    lines.push(`Watermark layer${scan.layers.names.length === 1 ? "" : "s"}${names ? `: ${names}` : ""}, on ${where(scan.layers.pages)}`);
  }
  if (scan.text.count) lines.push(`Matching text on ${where(scan.text.pages)}${samples(scan.text)}`);
  return lines;
}

/** Page 1 at a fixed width, before or after. */
function Figure({ src, onVisible, caption }: { src?: string; onVisible: () => void; caption: string }) {
  return (
    <figure className={styles.figure}>
      <div className={styles.frame}>
        <LazyThumb src={src} onVisible={onVisible} />
      </div>
      <figcaption className={styles.caption}>{caption}</figcaption>
    </figure>
  );
}

/** Find watermarks added to a PDF (tagged blocks, annotations, layers or a given text) and take them out. */
export default function RemoveWatermarkTool() {
  const preview = usePdfPreview(() => setPages(""));
  const { file, total, password, setStatus } = preview;
  const [scan, setScan] = useState<Scan | null>(null);
  const [scanning, setScanning] = useState(false);
  const [match, setMatch] = useState("");
  const [scannedText, setScannedText] = useState("");
  const [wantText, setWantText] = useState(false);
  const [pages, setPages] = useState("");
  const [busy, setBusy] = useState(false);
  const [summary, setSummary] = useState<string | null>(null);
  const [after, setAfter] = useState<string | undefined>(undefined);
  const result = useRef<ThumbSource | null>(null);
  const scanId = useRef(0);

  function clearResult() {
    result.current?.close();
    result.current = null;
    setAfter(undefined);
    setSummary(null);
  }

  useEffect(() => () => result.current?.close(), []);

  async function runScan(withText: string) {
    if (!file) return;
    const id = ++scanId.current;
    setScanning(true);
    setStatus({ kind: "info", text: withText ? `Looking for '${withText}'…` : "Looking for watermarks…" });
    const form = new FormData();
    form.append("file", file);
    form.append("action", "scan");
    if (withText) form.append("text", withText);
    if (password) form.append("password", password);
    try {
      const response = await fetch("/api/pdf/remove-watermark", { method: "POST", body: form });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error ?? response.statusText);
      if (id !== scanId.current) return;
      setScan(data as Scan);
      setScannedText(withText);
      setStatus(null);
    } catch (error) {
      if (id === scanId.current) setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      if (id === scanId.current) setScanning(false);
    }
  }

  useEffect(() => {
    setScan(null);
    setMatch("");
    setScannedText("");
    setWantText(false);
    clearResult();
    if (file && total) void runScan("");
  }, [file, total]);

  async function remove() {
    if (!file || !scan) return;
    const spec = cleanSpec(pages, total);
    if (spec === null) return setStatus({ kind: "error", text: "Those pages aren't in this PDF" });
    setBusy(true);
    clearResult();
    setStatus({ kind: "info", text: "Removing watermarks…" });
    const name = outputName(file, "unwatermarked");
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("action", "remove");
      form.append("pages", spec);
      if (scannedText) form.append("text", scannedText);
      if (password) form.append("password", password);
      const response = await fetch("/api/pdf/remove-watermark", { method: "POST", body: form });
      if (!response.ok) {
        const { error } = await response.json().catch(() => ({ error: response.statusText }));
        throw new Error(error);
      }
      const header = decodeURIComponent(response.headers.get(SUMMARY_HEADER) ?? "");
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      Object.assign(document.createElement("a"), { href: url, download: name }).click();
      URL.revokeObjectURL(url);
      setSummary(header || "Removed the watermarks");
      setStatus({ kind: "ok", text: `Saved ${name}` });
      // The result has no password: it is written without encryption.
      const doc = await loadPdf(await blob.arrayBuffer());
      result.current = new ThumbSource(doc, (page, thumb) => page === 1 && setAfter(thumb));
      result.current.request(1);
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  const lines = scan ? linesOf(scan) : [];
  const found = !!scan && scan.total > 0;
  const showTextField = !!scan && (!found || wantText || scannedText !== "");

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <div className={styles.layout}>
          <div className={styles.controls}>
            {scanning && !scan && <p className={styles.muted}>Looking for watermarks…</p>}

            {scan && (
              <div className={styles.panel}>
                <h3>{found ? "Watermarks found" : scannedText ? `No text matching '${scannedText}'` : "No removable watermark found"}</h3>
                {found ? (
                  <ul className={styles.items}>
                    {lines.map((line) => (
                      <li key={line}>{line}</li>
                    ))}
                  </ul>
                ) : (
                  <p>
                    The watermark may be part of the page itself, for example drawn into a scanned image. That can't be
                    taken out without changing the page. If the watermark is text, type its exact words below to look for
                    text that shows only those words.
                  </p>
                )}

                {showTextField && (
                  <form
                    className={styles.row}
                    onSubmit={(event) => {
                      event.preventDefault();
                      void runScan(match.trim());
                    }}
                  >
                    <label className="spec">
                      Watermark text
                      <input value={match} maxLength={200} placeholder="DRAFT" onChange={(event) => setMatch(event.target.value)} />
                    </label>
                    <button type="submit" disabled={scanning || !match.trim() || match.trim() === scannedText}>
                      {scanning ? "Looking…" : "Look for this text"}
                    </button>
                  </form>
                )}
                {found && !showTextField && (
                  <p className={styles.hint}>
                    Text stamps that aren't tagged as watermarks are left alone.{" "}
                    <button className="link-button" onClick={() => setWantText(true)}>
                      Also match a watermark text
                    </button>
                  </p>
                )}

                {found && (
                  <div className={styles.row}>
                    <PagesField value={pages} onChange={setPages} total={total} />
                    <button className="primary" disabled={busy || scanning} onClick={() => void remove()}>
                      {busy ? "Removing…" : "Remove"}
                    </button>
                  </div>
                )}
              </div>
            )}

            {summary && (
              <div className={styles.panel}>
                <h3>Done</h3>
                <p>{summary}</p>
              </div>
            )}
          </div>

          <div className={styles.compare}>
            <Figure src={preview.thumbs[1]} onVisible={() => preview.requestThumb(1)} caption="Page 1 before" />
            {summary && <Figure src={after} onVisible={() => result.current?.request(1)} caption="Page 1 after" />}
          </div>
        </div>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
