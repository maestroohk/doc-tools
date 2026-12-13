"use client";

import { useEffect, useRef, useState } from "react";
import { ThumbSource } from "@/lib/thumbs";
import { loadPdf } from "@/lib/usePdfPreview";

export type PdfFile = {
  id: string;
  file: File;
  /** File name without .pdf, for captions. */
  stem: string;
  total: number;
  thumbs: Record<number, string>;
  password: string;
  needsPassword: boolean;
  error?: string;
};

let nextId = 0;

/**
 * Loads several PDFs in the browser for preview: page counts, per-file passwords, and
 * thumbnails drawn on demand (requestThumb) so files with hundreds of pages stay quick.
 * `onReady(file)` fires once a file's page count is known (e.g. to add its pages to a list).
 */
export function usePdfFiles(onReady?: (file: PdfFile) => void) {
  const [files, setFiles] = useState<PdfFile[]>([]);
  const buffers = useRef(new Map<string, ArrayBuffer>());
  const sources = useRef(new Map<string, ThumbSource>());

  useEffect(() => () => sources.current.forEach((source) => source.close()), []);

  function patch(id: string, change: Partial<PdfFile> | ((f: PdfFile) => Partial<PdfFile>)) {
    setFiles((list) => list.map((f) => (f.id === id ? { ...f, ...(typeof change === "function" ? change(f) : change) } : f)));
  }

  async function load(entry: PdfFile, password = "") {
    const buffer = buffers.current.get(entry.id) ?? (await entry.file.arrayBuffer());
    buffers.current.set(entry.id, buffer);
    try {
      const doc = await loadPdf(buffer, password || undefined);
      if (!buffers.current.has(entry.id)) return void doc.loadingTask.destroy(); // removed meanwhile
      sources.current.get(entry.id)?.close();
      sources.current.set(
        entry.id,
        new ThumbSource(doc, (page, url) => patch(entry.id, (f) => ({ thumbs: { ...f.thumbs, [page]: url } }))),
      );
      const ready = { ...entry, password, needsPassword: false, error: undefined, total: doc.numPages };
      patch(entry.id, ready);
      onReady?.(ready);
    } catch (error) {
      if ((error as Error).name === "PasswordException") {
        patch(entry.id, { needsPassword: true, error: password ? "Wrong password" : undefined });
      } else {
        patch(entry.id, { error: `Could not read this PDF: ${(error as Error).message}` });
      }
    }
  }

  /** Adds PDFs; returns the names of files that were skipped because they are not PDFs. */
  function add(list: FileList | File[]): string[] {
    const skipped: string[] = [];
    const entries: PdfFile[] = [];
    for (const file of Array.from(list)) {
      if (!file.name.toLowerCase().endsWith(".pdf")) {
        skipped.push(file.name);
        continue;
      }
      entries.push({
        id: `f${++nextId}`,
        file,
        stem: file.name.replace(/\.pdf$/i, ""),
        total: 0,
        thumbs: {},
        password: "",
        needsPassword: false,
      });
    }
    setFiles((current) => [...current, ...entries]);
    entries.forEach((entry) => void load(entry));
    return skipped;
  }

  function remove(id: string) {
    buffers.current.delete(id);
    sources.current.get(id)?.close();
    sources.current.delete(id);
    setFiles((list) => list.filter((f) => f.id !== id));
  }

  function move(id: string, delta: number) {
    setFiles((list) => {
      const from = list.findIndex((f) => f.id === id);
      const to = from + delta;
      if (from < 0 || to < 0 || to >= list.length) return list;
      const next = [...list];
      next.splice(to, 0, next.splice(from, 1)[0]);
      return next;
    });
  }

  function unlock(id: string, password: string) {
    const entry = files.find((f) => f.id === id);
    if (entry) void load(entry, password);
  }

  function clear() {
    buffers.current.clear();
    sources.current.forEach((source) => source.close());
    sources.current.clear();
    setFiles([]);
  }

  const requestThumb = (id: string, page: number) => sources.current.get(id)?.request(page);

  return { files, add, remove, move, unlock, clear, requestThumb };
}
