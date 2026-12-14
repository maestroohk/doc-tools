"use client";

/** Pieces shared by the watermark, page-numbers, resize and crop screens. */

import { useEffect, useState, type ReactNode } from "react";
import { fromSpec } from "@/lib/pages";
import { download, loadPdf, type PdfPreview } from "@/lib/usePdfPreview";
import LazyThumb from "@/components/LazyThumb";
import styles from "./edit-shared.module.css";

/** Page size in points as displayed (crop box, after rotation). */
export type PageSize = { width: number; height: number };

const MAX_SIZES = 2000;

/** Displayed size of every page (up to 2000) of the open PDF. */
export function usePageSizes(preview: PdfPreview): PageSize[] {
  const { file, total, password } = preview;
  const [sizes, setSizes] = useState<PageSize[]>([]);

  useEffect(() => {
    setSizes([]);
    if (!file || !total) return;
    let cancelled = false;
    void (async () => {
      const doc = await loadPdf(await file.arrayBuffer(), password || undefined);
      try {
        const found: PageSize[] = [];
        for (let n = 1; n <= Math.min(doc.numPages, MAX_SIZES) && !cancelled; n++) {
          const viewport = (await doc.getPage(n)).getViewport({ scale: 1 });
          found.push({ width: viewport.width, height: viewport.height });
        }
        if (!cancelled) setSizes(found);
      } finally {
        void doc.loadingTask.destroy();
      }
    })().catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [file, total, password]);

  return sizes;
}

const PREVIEW_WIDTH = 300;

/**
 * Page 1 at a fixed width with an overlay drawn on top. `overlay` receives the scale in CSS pixels per
 * PDF point, so overlays can be laid out in points like the real result.
 */
export function PagePreview({
  preview,
  size,
  overlay,
  caption,
}: {
  preview: PdfPreview;
  size?: PageSize;
  overlay: (scale: number, size: PageSize) => ReactNode;
  caption?: ReactNode;
}) {
  const page = size ?? { width: 612, height: 792 };
  const scale = PREVIEW_WIDTH / page.width;
  return (
    <figure className={styles.figure}>
      <div className={styles.frame} style={{ width: PREVIEW_WIDTH, height: page.height * scale }}>
        <LazyThumb src={preview.thumbs[1]} onVisible={() => preview.requestThumb(1)} />
        <div className={styles.overlay}>{size && overlay(scale, page)}</div>
      </div>
      {caption && <figcaption className={styles.caption}>{caption}</figcaption>}
    </figure>
  );
}

/** Page selection field ("" means every page). */
export function PagesField({ value, onChange, total, label = "Pages" }: { value: string; onChange: (v: string) => void; total: number; label?: string }) {
  return (
    <label className="spec">
      {label}
      <input value={value} placeholder={`All (1-${total})`} onChange={(event) => onChange(event.target.value)} />
    </label>
  );
}

/** Count of pages a spec selects; every page when blank. */
export function selectedCount(spec: string, total: number): number {
  return spec.trim() ? fromSpec(spec, total).size : total;
}

/** "1-3,5" in the form the API accepts, or "" for all pages; null if it selects nothing. */
export function cleanSpec(spec: string, total: number): string | null {
  if (!spec.trim()) return "";
  const pages = [...fromSpec(spec, total)].sort((a, b) => a - b);
  if (!pages.length) return null;
  return pages.join(",");
}

/** POST the form, download the result and report it in the status line. */
export async function submit(preview: PdfPreview, url: string, form: FormData, name: string, done: string) {
  const { file, password, setStatus } = preview;
  if (!file) return;
  form.append("file", file);
  if (password) form.append("password", password);
  try {
    const response = await fetch(url, { method: "POST", body: form });
    const summary = decodeURIComponent(response.headers.get("X-Doctools-Summary") ?? "");
    await download(response, name);
    setStatus({ kind: "ok", text: `Saved ${name} (${summary || done})` });
  } catch (error) {
    setStatus({ kind: "error", text: (error as Error).message });
  }
}

export const outputName = (file: File | null, suffix: string) => `${(file?.name ?? "document.pdf").replace(/\.pdf$/i, "")}-${suffix}.pdf`;

const PAPERS: { name: string; width: number; height: number }[] = [
  { name: "A3", width: 841.89, height: 1190.55 },
  { name: "A4", width: 595.28, height: 841.89 },
  { name: "A5", width: 419.53, height: 595.28 },
  { name: "Letter", width: 612, height: 792 },
  { name: "Legal", width: 612, height: 1008 },
];

/** "A4 portrait" or "200 × 300 mm". */
export function describeSize({ width, height }: PageSize): string {
  const [short, long] = [Math.min(width, height), Math.max(width, height)];
  const paper = PAPERS.find((p) => Math.abs(p.width - short) < 2 && Math.abs(p.height - long) < 2);
  const turn = width > height ? "landscape" : "portrait";
  const mm = (v: number) => Math.round((v * 25.4) / 72);
  return paper ? `${paper.name} ${turn}` : `${mm(width)} × ${mm(height)} mm`;
}

/** Width of a text in a sans-serif font, in units of the font size (for overlay previews). */
export function measure(text: string, bold = false): number {
  if (typeof document === "undefined") return text.length * 0.6;
  const context = document.createElement("canvas").getContext("2d");
  if (!context) return text.length * 0.6;
  context.font = `${bold ? "bold " : ""}100px Helvetica, Arial, sans-serif`;
  return context.measureText(text).width / 100;
}
