"use client";

import { useEffect, useMemo, useState } from "react";
import { toSpec } from "@/lib/pages";
import { download, usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import JobProgress from "@/components/JobProgress";
import { useJob } from "@/lib/useJob";
import LazyThumb from "@/components/LazyThumb";
import { TileSizeControl, useTileSize } from "@/components/TileSize";

type PageInk = { page: number; ink: number; blank: boolean; empty: boolean };

const DEFAULT_THRESHOLD = 0.1;
const MAX_THRESHOLD = 1;

/** Finds blank pages (like the backs of single-sided scans) and saves the PDF without them. */
export default function RemoveBlankTool() {
  const [ink, setInk] = useState<PageInk[] | null>(null);
  const [threshold, setThreshold] = useState(DEFAULT_THRESHOLD);
  const [marked, setMarked] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState(false);
  const detection = useJob();
  const { start: startDetection, cancel: cancelDetection } = detection;
  const [attempt, setAttempt] = useState(0);
  const preview = usePdfPreview(() => {
    setInk(null);
    setMarked(new Set());
  });
  const { file, total, thumbs, requestThumb, password, setStatus } = preview;
  const tiles = useTileSize();

  // Detection runs once per file; the slider then re-applies the threshold to the measured ink.
  useEffect(() => {
    if (!file || !total) return;
    let cancelled = false;
    setStatus(null);
    const form = new FormData();
    form.append("file", file);
    form.append("action", "detect");
    form.append("threshold", String(threshold));
    if (password) form.append("password", password);
    startDetection(form, "/api/pdf/remove-blank")
      .then(async (response) => {
        if (!response) return null; // cancelled
        const data = await response.json().catch(() => ({ error: response.statusText }));
        if (!response.ok) throw new Error(data.error);
        return data as { pages: PageInk[] };
      })
      .then((result) => {
        if (cancelled) return;
        if (!result) {
          setStatus({ kind: "info", text: "Cancelled. Use Check pages to look for blank pages again." });
          return;
        }
        const { pages } = result;
        setInk(pages);
        const blank = pages.filter((p) => p.blank).map((p) => p.page);
        setMarked(new Set(blank));
        setStatus({
          kind: "info",
          text: blank.length ? `Found ${blank.length} blank page${blank.length === 1 ? "" : "s"}. Click a page to change its mark.` : "No blank pages found. Click pages to mark them yourself, or raise the sensitivity.",
        });
      })
      .catch((error: Error) => !cancelled && setStatus({ kind: "error", text: error.message }));
    return () => {
      cancelled = true;
      cancelDetection();
    };
    // Only a new file (or page count, or Check pages) re-runs detection; the slider works on the measured ink.
  }, [file, total, attempt]);

  function applyThreshold(value: number) {
    setThreshold(value);
    if (ink) setMarked(new Set(ink.filter((p) => p.empty || p.ink <= value).map((p) => p.page)));
  }

  function toggle(number: number) {
    const next = new Set(marked);
    if (next.has(number)) next.delete(number);
    else next.add(number);
    setMarked(next);
  }

  async function save() {
    if (!file || marked.size >= total) return;
    setBusy(true);
    setStatus({ kind: "info", text: `Removing ${marked.size} page${marked.size === 1 ? "" : "s"}…` });
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("action", "save");
      form.append("remove", toSpec(marked));
      if (password) form.append("password", password);
      const name = `${file.name.replace(/\.pdf$/i, "")}-no-blanks.pdf`;
      await download(await fetch("/api/pdf/remove-blank", { method: "POST", body: form }), name);
      setStatus({ kind: "ok", text: `Saved ${name} (removed ${marked.size}, ${total - marked.size} of ${total} pages left)` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  const byPage = useMemo(() => new Map((ink ?? []).map((p) => [p.page, p])), [ink]);
  const pageNumbers = useMemo(() => Array.from({ length: total }, (_, i) => i + 1), [total]);
  const allMarked = total > 0 && marked.size >= total;

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <>
          <div className="toolbar">
            <label className="spec" title="Pages with at most this much ink (as a share of the page) count as blank">
              Sensitivity
              <input
                type="range"
                min={0}
                max={MAX_THRESHOLD}
                step={0.01}
                value={threshold}
                disabled={!ink}
                onChange={(event) => applyThreshold(Number(event.target.value))}
                aria-valuetext={`Blank if ink is at most ${threshold.toFixed(2)}%`}
              />
              <span>≤ {threshold.toFixed(2)}% ink</span>
            </label>
            <TileSizeControl size={tiles.size} onChange={tiles.choose} />
            <span className="summary">
              {ink
                ? `${marked.size} of ${total} pages marked for removal · click a page to change`
                : detection.running
                  ? "Checking pages…"
                  : "Not checked yet"}
            </span>
            {!ink && !detection.running && (
              <button type="button" className="link-button" onClick={() => setAttempt((n) => n + 1)}>
                Check pages
              </button>
            )}
            <button className="primary" disabled={busy || !ink || allMarked} onClick={save} title={allMarked ? "That would leave no pages" : undefined}>
              {busy ? "Working…" : marked.size ? `Remove ${marked.size} page${marked.size === 1 ? "" : "s"} & download` : "Download unchanged"}
            </button>
          </div>

          <JobProgress job={detection} starting="Checking pages…" />

          <ol className="grid mode-remove" {...tiles.gridProps}>
            {pageNumbers.map((n) => {
              const selected = marked.has(n);
              const info = byPage.get(n);
              return (
                <li key={n}>
                  <button
                    className={`page${selected ? " selected" : ""}`}
                    aria-pressed={selected}
                    aria-label={`Page ${n}${selected ? ", will be removed" : ""}`}
                    onClick={() => toggle(n)}
                  >
                    <LazyThumb src={thumbs[n]} onVisible={() => requestThumb(n)} />
                    <span className="number">{n}</span>
                  </button>
                  <span className="caption">
                    {info ? (info.empty ? "empty page" : `${info.ink.toFixed(2)}% ink`) : " "}
                    {selected ? " · remove" : ""}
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
