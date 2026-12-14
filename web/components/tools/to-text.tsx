"use client";

import { useState } from "react";
import { fromSpec, toSpec } from "@/lib/pages";
import { usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";

type Format = "txt" | "md";
type Result = { text: string; format: Format; pagesWithText: number | null; pages: number | null };

const FORMATS: { value: Format; label: string; title: string }[] = [
  { value: "txt", label: "Plain text", title: "The text of each page, with a separator line between pages" },
  { value: "md", label: "Markdown", title: "Headings, bold text, paragraphs and bullet lists, guessed from the fonts" },
];

/** Gets the text out of a PDF as plain text or Markdown, to copy or download. */
export default function ToTextTool() {
  const [format, setFormat] = useState<Format>("txt");
  const [layout, setLayout] = useState(false);
  const [specText, setSpecText] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<Result | null>(null);
  const preview = usePdfPreview((count) => {
    setSpecText(toSpec(new Set(Array.from({ length: count }, (_, i) => i + 1))));
    setResult(null);
  });
  const { file, total, password, setStatus } = preview;
  const selected = fromSpec(specText, total);

  async function convert() {
    if (!file || !selected.size) return;
    setBusy(true);
    setStatus({ kind: "info", text: "Reading text…" });
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("format", format);
      form.append("layout", String(layout && format === "txt"));
      if (selected.size < total) form.append("pages", toSpec(selected));
      if (password) form.append("password", password);
      const response = await fetch("/api/pdf/to-text", { method: "POST", body: form });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error ?? response.statusText);
      setResult({ ...data, format });
      const { pagesWithText, pages } = data as Result;
      if (pages && pagesWithText !== null && pagesWithText < pages) {
        setStatus({
          kind: "info",
          text:
            pagesWithText === 0
              ? "No text found. The pages are probably scans: run Make searchable (OCR) first."
              : `${pages - pagesWithText} of ${pages} pages have no text (probably scans). Run Make searchable (OCR) to read them.`,
        });
      } else {
        setStatus(null);
      }
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  async function copy() {
    if (!result) return;
    await navigator.clipboard.writeText(result.text);
    setStatus({ kind: "ok", text: "Copied" });
  }

  function save() {
    if (!result || !file) return;
    const type = result.format === "md" ? "text/markdown" : "text/plain";
    const url = URL.createObjectURL(new Blob([result.text], { type: `${type};charset=utf-8` }));
    const name = `${file.name.replace(/\.pdf$/i, "")}.${result.format}`;
    Object.assign(document.createElement("a"), { href: url, download: name }).click();
    URL.revokeObjectURL(url);
  }

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <div className="toolbar">
          <div className="segmented" role="radiogroup" aria-label="Format">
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
          {format === "txt" && (
            <label className="spec" title="Keeps columns and indentation by padding with spaces">
              <input type="checkbox" checked={layout} onChange={(event) => setLayout(event.target.checked)} />
              Keep layout
            </label>
          )}
          <label className="spec">
            Pages
            <input value={specText} placeholder="e.g. 1-5" onChange={(event) => setSpecText(event.target.value)} />
          </label>
          <span className="summary">
            {selected.size} of {total} pages
          </span>
          <button className="primary" disabled={busy || !selected.size} onClick={convert}>
            {busy ? "Reading…" : "Get text"}
          </button>
        </div>
      )}

      {result && (
        <div className="ocr-result">
          <div className="ocr-result-head">
            <strong>{result.format === "md" ? "Markdown" : "Plain text"}</strong>
            <span style={{ display: "flex", gap: 16 }}>
              <button className="link-button" onClick={copy}>
                Copy
              </button>
              <button className="link-button" onClick={save}>
                Download
              </button>
            </span>
          </div>
          <pre style={{ maxHeight: "60vh", overflow: "auto", whiteSpace: layout && result.format === "txt" ? "pre" : "pre-wrap" }}>
            {result.text}
          </pre>
        </div>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
