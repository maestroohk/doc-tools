"use client";

import { useEffect, useState } from "react";
import { usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import JobProgress from "@/components/JobProgress";
import { useJob } from "@/lib/useJob";

type Preset = "email" | "screen" | "print";

const PRESETS: { value: Preset; label: string; title: string; dpi: number; quality: number }[] = [
  { value: "email", label: "Smallest (email)", title: "100 DPI, JPEG quality 60: smallest file, fine for reading on screen", dpi: 100, quality: 60 },
  { value: "screen", label: "Balanced (screen)", title: "150 DPI, JPEG quality 70: good on screen, much smaller", dpi: 150, quality: 70 },
  { value: "print", label: "High quality (print)", title: "300 DPI, JPEG quality 85: keeps print quality, smaller savings", dpi: 300, quality: 85 },
];

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} bytes`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

type Result = { url: string; name: string; before: number; after: number; summary: string };

/** Makes a big (scanned) PDF small enough to email by downsampling and recompressing its images. */
export default function CompressTool() {
  const [preset, setPreset] = useState<Preset>("email");
  const [dpi, setDpi] = useState("");
  const [quality, setQuality] = useState("");
  const [grayscale, setGrayscale] = useState(false);
  const job = useJob();
  const busy = job.running;
  const [result, setResult] = useState<Result | null>(null);
  const preview = usePdfPreview(() => setResult(null));
  const { file, total, password, setStatus } = preview;

  useEffect(() => () => void (result && URL.revokeObjectURL(result.url)), [result]);

  const chosen = PRESETS.find((p) => p.value === preset)!;
  const dpiValue = Number(dpi);
  const qualityValue = Number(quality);
  const dpiInvalid = dpi !== "" && (!Number.isInteger(dpiValue) || dpiValue < 36 || dpiValue > 1200);
  const qualityInvalid = quality !== "" && (!Number.isInteger(qualityValue) || qualityValue < 1 || qualityValue > 95);

  async function shrink() {
    if (!file) return;
    setResult(null);
    setStatus(null);
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("preset", preset);
      if (dpi) form.append("dpi", dpi);
      if (quality) form.append("quality", quality);
      if (grayscale) form.append("grayscale", "true");
      if (password) form.append("password", password);
      const response = await job.start(form, "/api/pdf/compress");
      if (!response) {
        setStatus({ kind: "info", text: "Cancelled" });
        return;
      }
      if (!response.ok) {
        const { error } = await response.json().catch(() => ({ error: response.statusText }));
        throw new Error(error);
      }
      const summary = decodeURIComponent(response.headers.get("X-Doctools-Summary") ?? "");
      const blob = await response.blob();
      const name = `${file.name.replace(/\.pdf$/i, "")}-small.pdf`;
      const url = URL.createObjectURL(blob);
      setResult({ url, name, before: file.size, after: blob.size, summary });
      Object.assign(document.createElement("a"), { href: url, download: name }).click();
      setStatus({ kind: "ok", text: blob.size < file.size ? `Saved ${name}` : `Saved ${name}. It could not be made smaller, so it is unchanged.` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    }
  }

  const saved = result && result.after < result.before ? Math.round((100 * (result.before - result.after)) / result.before) : 0;

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {file && total > 0 && (
        <>
          <div className="toolbar">
            <div className="segmented" role="radiogroup" aria-label="Size preset">
              {PRESETS.map(({ value, label, title }) => (
                <button
                  key={value}
                  type="button"
                  title={title}
                  role="radio"
                  aria-checked={preset === value}
                  className={preset === value ? "active" : ""}
                  onClick={() => setPreset(value)}
                >
                  {label}
                </button>
              ))}
            </div>
            <span className="summary">Now {formatSize(file.size)}</span>
            <button className="primary" disabled={busy || dpiInvalid || qualityInvalid} onClick={shrink}>
              {busy ? "Shrinking…" : "Shrink"}
            </button>
          </div>

          <JobProgress job={job} />

          <details>
            <summary>Advanced</summary>
            <div className="toolbar">
              <label className="spec" title="Images sharper than this are scaled down">
                Resolution (DPI)
                <input
                  type="number"
                  min={36}
                  max={1200}
                  value={dpi}
                  placeholder={String(chosen.dpi)}
                  onChange={(event) => setDpi(event.target.value)}
                  aria-invalid={dpiInvalid}
                />
              </label>
              <label className="spec" title="JPEG quality 1–95; lower is smaller">
                Quality
                <input
                  type="number"
                  min={1}
                  max={95}
                  value={quality}
                  placeholder={String(chosen.quality)}
                  onChange={(event) => setQuality(event.target.value)}
                  aria-invalid={qualityInvalid}
                />
              </label>
              <label className="spec">
                <input type="checkbox" checked={grayscale} onChange={(event) => setGrayscale(event.target.checked)} />
                Greyscale
              </label>
            </div>
          </details>

          {result && (
            <div className="notice">
              <strong>
                {formatSize(result.before)} → {formatSize(result.after)}
                {saved > 0 ? ` (${saved}% smaller)` : ""}
              </strong>
              <p>
                <a href={result.url} download={result.name}>
                  Download {result.name} again
                </a>
              </p>
            </div>
          )}
        </>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
