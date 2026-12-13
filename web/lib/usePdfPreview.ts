"use client";

import { useEffect, useRef, useState } from "react";
import type { PDFDocumentProxy } from "pdfjs-dist";
import { ThumbSource } from "@/lib/thumbs";

export type Status = { kind: "info" | "error" | "ok"; text: string } | null;

export async function loadPdf(bytes: ArrayBuffer, password?: string): Promise<PDFDocumentProxy> {
  const pdfjs = await import("pdfjs-dist");
  pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";
  return pdfjs.getDocument({ data: new Uint8Array(bytes.slice(0)), password }).promise;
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
  const source = useRef<ThumbSource | null>(null);

  useEffect(() => () => source.current?.close(), []);

  async function open(nextFile: File, nextPassword = "") {
    const id = ++loadId.current;
    const buffer = bytes && file === nextFile ? bytes : await nextFile.arrayBuffer();
    setFile(nextFile);
    setBytes(buffer);
    source.current?.close();
    source.current = null;
    setThumbs({});
    setTotal(0);
    setStatus({ kind: "info", text: "Reading PDF…" });
    try {
      const doc = await loadPdf(buffer, nextPassword || undefined);
      if (id !== loadId.current) return;
      setNeedsPassword(false);
      // Thumbnails are drawn on demand as tiles scroll into view (see LazyThumb).
      source.current = new ThumbSource(doc, (page, url) => {
        if (id === loadId.current) setThumbs((current) => ({ ...current, [page]: url }));
      });
      setTotal(doc.numPages);
      onLoaded?.(doc.numPages);
      setStatus(null);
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

  const requestThumb = (page: number) => source.current?.request(page);

  return { file, total, thumbs, requestThumb, password, setPassword, needsPassword, status, setStatus, open, choose };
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
