"use client";

import { useEffect, useMemo, useState } from "react";
import { fromSpec, toSpec } from "@/lib/pages";
import { loadPdf, usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import LazyThumb from "@/components/LazyThumb";
import { TileSizeControl, useTileSize } from "@/components/TileSize";
import OcrExport from "@/components/OcrExport";

type Engine = { available: boolean; languages: string[]; error?: string } | null;

const LANGUAGE_NAMES: Record<string, string> = {
  eng: "English", fra: "French", deu: "German", spa: "Spanish", ita: "Italian", por: "Portuguese",
  nld: "Dutch", swa: "Swahili", ara: "Arabic", chi_sim: "Chinese (simplified)", lug: "Luganda",
};

async function pageText(blob: Blob, number: number): Promise<string> {
  const doc = await loadPdf(await blob.arrayBuffer());
  try {
    const content = await (await doc.getPage(number)).getTextContent();
    return content.items.map((item) => ("str" in item ? item.str + (item.hasEOL ? "\n" : " ") : "")).join("").trim();
  } finally {
    void doc.loadingTask.destroy();
  }
}

/** Adds an invisible OCR text layer so a scanned PDF can be searched and copied from. */
export default function PdfOcr() {
  const [engine, setEngine] = useState<Engine>(null);
  const [lang, setLang] = useState("eng");
  const [included, setIncluded] = useState<Set<number>>(new Set());
  const [specText, setSpecText] = useState("");
  const [redo, setRedo] = useState(false);
  const [busy, setBusy] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [result, setResult] = useState<{ url: string; name: string; text: string; page: number } | null>(null);
  const preview = usePdfPreview((count) => {
    const all = new Set(Array.from({ length: count }, (_, i) => i + 1));
    setIncluded(all);
    setSpecText(toSpec(all));
    setResult(null);
  });
  const { file, total, thumbs, requestThumb, password, setStatus } = preview;
  const tiles = useTileSize();

  useEffect(() => {
    fetch("/api/pdf/ocr")
      .then((r) => r.json())
      .then((data: Engine) => {
        setEngine(data);
        if (data?.languages.length && !data.languages.includes("eng")) setLang(data.languages[0]);
      })
      .catch(() => setEngine({ available: false, languages: [], error: "Could not reach the server" }));
  }, []);

  useEffect(() => {
    if (!busy) return;
    const start = Date.now();
    const timer = setInterval(() => setElapsed(Math.round((Date.now() - start) / 1000)), 500);
    return () => clearInterval(timer);
  }, [busy]);

  useEffect(() => () => void (result && URL.revokeObjectURL(result.url)), [result]);

  function update(next: Set<number>) {
    setIncluded(next);
    setSpecText(toSpec(next));
  }

  async function run() {
    if (!file || !included.size) return;
    setBusy(true);
    setElapsed(0);
    setResult(null);
    setStatus({ kind: "info", text: `Reading text on ${included.size} page${included.size === 1 ? "" : "s"}…` });
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("lang", lang);
      form.append("pages", toSpec(included));
      form.append("redo", String(redo));
      if (password) form.append("password", password);
      const response = await fetch("/api/pdf/ocr", { method: "POST", body: form });
      if (!response.ok) {
        const { error } = await response.json().catch(() => ({ error: response.statusText }));
        throw new Error(error);
      }
      const summary = decodeURIComponent(response.headers.get("X-Doctools-Summary") ?? "");
      const blob = await response.blob();
      const name = `${file.name.replace(/\.pdf$/i, "")}-searchable.pdf`;
      const first = Math.min(...included);
      const url = URL.createObjectURL(blob);
      setResult({ url, name, text: await pageText(blob, first), page: first });
      Object.assign(document.createElement("a"), { href: url, download: name }).click();
      setStatus({ kind: "ok", text: `Saved ${name}${summary ? ` (${summary})` : ""}` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  const pageNumbers = useMemo(() => Array.from({ length: total }, (_, i) => i + 1), [total]);

  if (engine && !engine.available) {
    return (
      <section className="picker">
        <div className="notice">
          <strong>OCR engine not found.</strong>
          <p>{engine.error}</p>
          <p>Install it once, then reload this page:</p>
          <pre>winget install UB-Mannheim.TesseractOCR</pre>
        </div>
      </section>
    );
  }

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <>
          <div className="toolbar">
            <label className="spec">
              Language
              <select value={lang} onChange={(event) => setLang(event.target.value)} disabled={!engine}>
                {(engine?.languages ?? ["eng"]).map((code) => (
                  <option key={code} value={code}>
                    {LANGUAGE_NAMES[code] ?? code}
                  </option>
                ))}
              </select>
            </label>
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
            <label className="spec" title="By default, pages that already contain text are left as they are">
              <input type="checkbox" checked={redo} onChange={(event) => setRedo(event.target.checked)} />
              Re-read pages that already have text
            </label>
            <TileSizeControl size={tiles.size} onChange={tiles.choose} />
            <span className="summary">{busy ? `Working… ${elapsed}s` : `${included.size} of ${total} pages`}</span>
            <button className="primary" disabled={busy || !included.size || !engine} onClick={run}>
              {busy ? "Reading text…" : "Make searchable"}
            </button>
          </div>

          {result && (
            <div className="ocr-result">
              <div className="ocr-result-head">
                <strong>Text found on page {result.page}</strong>
                <a href={result.url} download={result.name}>
                  Download again
                </a>
              </div>
              <pre>{result.text || "(no text was recognised on this page)"}</pre>
            </div>
          )}

          <ol className="grid mode-keep" {...tiles.gridProps}>
            {pageNumbers.map((n) => {
              const selected = included.has(n);
              return (
                <li key={n}>
                  <button
                    className={`page${selected ? " selected" : " dropped"}`}
                    aria-pressed={selected}
                    aria-label={`Page ${n}`}
                    onClick={() => {
                      const next = new Set(included);
                      if (selected) next.delete(n);
                      else next.add(n);
                      update(next);
                    }}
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

      <OcrExport file={file} password={password} lang={lang} pages={total > 0 ? toSpec(included) : ""} />
    </section>
  );
}
