"use client";

import { useRef, useState } from "react";
import type { PDFDocumentProxy } from "pdfjs-dist";

export const THUMB_WIDTH = 160;

export type Status = { kind: "info" | "error" | "ok"; text: string } | null;

export async function loadPdf(bytes: ArrayBuffer, password?: string): Promise<PDFDocumentProxy> {
  const pdfjs = await import("pdfjs-dist");
  pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";
  return pdfjs.getDocument({ data: new Uint8Array(bytes.slice(0)), password }).promise;
}

async function renderThumb(doc: PDFDocumentProxy, number: number): Promise<string> {
  const page = await doc.getPage(number);
  const base = page.getViewport({ scale: 1 });
  const viewport = page.getViewport({ scale: (THUMB_WIDTH * 2) / base.width });
  const canvas = document.createElement("canvas");
  canvas.width = Math.ceil(viewport.width);
  canvas.height = Math.ceil(viewport.height);
  await page.render({ canvas, viewport }).promise;
  page.cleanup();
  return canvas.toDataURL("image/jpeg", 0.8);
}

/** Loads a dropped PDF in the browser and renders page thumbnails (shared by every PDF tool). */
export function usePdfPreview(onLoaded?: (total: number) => void) {
  const [file, setFile] = useState<File | null>(null);
  const [bytes, setBytes] = useState<ArrayBuffer | null>(null);
  const [password, setPassword] = useState("");
  const [needsPassword, setNeedsPassword] = useState(false);
  const [total, setTotal] = useState(0);
  const [thumbs, setThumbs] = useState<Record<number, string>>({});
  const [status, setStatus] = useState<Status>(null);
  const loadId = useRef(0);

  async function open(nextFile: File, nextPassword = "") {
    const id = ++loadId.current;
    const buffer = bytes && file === nextFile ? bytes : await nextFile.arrayBuffer();
    setFile(nextFile);
    setBytes(buffer);
    setThumbs({});
    setTotal(0);
    setStatus({ kind: "info", text: "Reading PDF…" });
    try {
      const doc = await loadPdf(buffer, nextPassword || undefined);
      if (id !== loadId.current) return;
      setNeedsPassword(false);
      setTotal(doc.numPages);
      onLoaded?.(doc.numPages);
      setStatus(null);
      for (let n = 1; n <= doc.numPages; n++) {
        const url = await renderThumb(doc, n);
        if (id !== loadId.current) return;
        setThumbs((current) => ({ ...current, [n]: url }));
      }
      void doc.loadingTask.destroy();
    } catch (error) {
      if (id !== loadId.current) return;
      if ((error as Error).name === "PasswordException") {
        setNeedsPassword(true);
        setStatus({ kind: nextPassword ? "error" : "info", text: nextPassword ? "Wrong password" : "This PDF needs a password" });
      } else {
        setStatus({ kind: "error", text: `Could not read this PDF: ${(error as Error).message}` });
      }
    }
  }

  function choose(files: FileList | null) {
    const picked = files?.[0];
    if (!picked) return;
    if (!picked.name.toLowerCase().endsWith(".pdf")) {
      setStatus({ kind: "error", text: `${picked.name} is not a PDF` });
      return;
    }
    setPassword("");
    setBytes(null);
    void open(picked);
  }

  return { file, total, thumbs, password, setPassword, needsPassword, status, setStatus, open, choose };
}

export type PdfPreview = ReturnType<typeof usePdfPreview>;

export async function download(response: Response, name: string) {
  if (!response.ok) {
    const { error } = await response.json().catch(() => ({ error: response.statusText }));
    throw new Error(error);
  }
  const url = URL.createObjectURL(await response.blob());
  const link = Object.assign(document.createElement("a"), { href: url, download: name });
  link.click();
  URL.revokeObjectURL(url);
}
