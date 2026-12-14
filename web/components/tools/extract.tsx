"use client";

import { useEffect, useState } from "react";
import { usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";

type Kind = "images" | "attachments" | "links";
type Counts = { images: number; duplicates: number; small: number; attachments: number; links: number };

const KINDS: { value: Kind; label: string; title: string }[] = [
  { value: "images", label: "Images", title: "Embedded pictures; JPEGs are saved untouched, others as PNG" },
  { value: "attachments", label: "Attached files", title: "Files embedded in the PDF, with their original names" },
  { value: "links", label: "Links", title: "links.csv: page, web address or target page, and position" },
];

const MIN_SIZES = [0, 16, 32, 64, 128];

function plural(n: number, word: string) {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

/** Saves a PDF's embedded images, attached files and links as one .zip. */
export default function ExtractTool() {
  const [kinds, setKinds] = useState<Set<Kind>>(new Set(["images", "attachments", "links"]));
  const [minSize, setMinSize] = useState(32);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ counts: Counts; kinds: Set<Kind>; url: string | null; name: string } | null>(null);
  const preview = usePdfPreview(() => setResult(null));
  const { file, total, password, setStatus } = preview;

  useEffect(() => () => void (result?.url && URL.revokeObjectURL(result.url)), [result]);

  function toggle(kind: Kind) {
    const next = new Set(kinds);
    if (next.has(kind)) next.delete(kind);
    else next.add(kind);
    setKinds(next);
  }

  async function extract() {
    if (!file || !kinds.size) return;
    setBusy(true);
    setResult(null);
    setStatus({ kind: "info", text: "Extracting…" });
    try {
      const form = new FormData();
      form.append("file", file);
      for (const kind of kinds) form.append(kind, "true");
      form.append("minSize", String(minSize));
      if (password) form.append("password", password);
      const response = await fetch("/api/pdf/extract", { method: "POST", body: form });
      if (!response.ok) {
        const { error } = await response.json().catch(() => ({ error: response.statusText }));
        throw new Error(error);
      }
      const name = `${file.name.replace(/\.pdf$/i, "")}-extracted.zip`;
      if ((response.headers.get("Content-Type") ?? "").includes("application/json")) {
        const { counts } = (await response.json()) as { counts: Counts };
        setResult({ counts, kinds, url: null, name });
        setStatus({ kind: "info", text: "Nothing to extract: no matching images, attached files or links were found." });
        return;
      }
      const counts = JSON.parse(decodeURIComponent(response.headers.get("X-Doctools-Counts") ?? "{}")) as Counts;
      const url = URL.createObjectURL(await response.blob());
      setResult({ counts, kinds, url, name });
      Object.assign(document.createElement("a"), { href: url, download: name }).click();
      setStatus({ kind: "ok", text: `Saved ${name}` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  const counts = result?.counts;
  const skipped = counts
    ? [counts.duplicates && `${counts.duplicates} duplicate`, counts.small && `${counts.small} too small`].filter(Boolean)
    : [];

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <div className="toolbar">
          {KINDS.map(({ value, label, title }) => (
            <label key={value} className="spec" title={title}>
              <input type="checkbox" checked={kinds.has(value)} onChange={() => toggle(value)} />
              {label}
            </label>
          ))}
          {kinds.has("images") && (
            <label className="spec" title="Skips icons, bullets and other tiny images">
              Skip images under
              <select value={minSize} onChange={(event) => setMinSize(Number(event.target.value))}>
                {MIN_SIZES.map((size) => (
                  <option key={size} value={size}>
                    {size ? `${size} px` : "nothing (keep all)"}
                  </option>
                ))}
              </select>
            </label>
          )}
          <span className="summary" />
          <button className="primary" disabled={busy || !kinds.size} onClick={extract}>
            {busy ? "Extracting…" : "Extract (.zip)"}
          </button>
        </div>
      )}

      {result && counts && (
        <div className="ocr-result">
          <div className="ocr-result-head">
            <strong>
              {[
                result.kinds.has("images") && plural(counts.images, "image"),
                result.kinds.has("attachments") && plural(counts.attachments, "attached file"),
                result.kinds.has("links") && plural(counts.links, "link"),
              ]
                .filter(Boolean)
                .join(", ")}
            </strong>
            {result.url && (
              <a href={result.url} download={result.name}>
                Download again
              </a>
            )}
          </div>
          {skipped.length > 0 && <p className="summary">Skipped {skipped.join(" and ")} images.</p>}
        </div>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
