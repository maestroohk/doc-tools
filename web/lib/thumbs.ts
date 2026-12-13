"use client";

import type { PDFDocumentProxy } from "pdfjs-dist";

/** Thumbnails are rendered at this width (CSS px); tiles scale them down. */
const RENDER_WIDTH = 300;
const CONCURRENCY = 3;

type Job = () => Promise<void>;
const queue: Job[] = [];
let running = 0;

function pump() {
  while (running < CONCURRENCY && queue.length) {
    // Newest requests first: the pages the user just scrolled to.
    const job = queue.pop()!;
    running++;
    void job().finally(() => {
      running--;
      pump();
    });
  }
}

/**
 * Renders page thumbnails of one open PDF on demand (when a tile scrolls into view),
 * so a 500-page file costs only the pages actually looked at.
 */
export class ThumbSource {
  private urls = new Map<number, string>();
  private pending = new Set<number>();
  private closed = false;

  constructor(
    private doc: PDFDocumentProxy,
    private onThumb: (page: number, url: string) => void,
  ) {}

  get pages() {
    return this.doc.numPages;
  }

  request(page: number) {
    if (this.closed || this.urls.has(page) || this.pending.has(page) || page < 1 || page > this.doc.numPages) return;
    this.pending.add(page);
    queue.push(async () => {
      if (this.closed) return;
      try {
        const url = await this.render(page);
        if (this.closed) return URL.revokeObjectURL(url);
        this.urls.set(page, url);
        this.onThumb(page, url);
      } catch {
        // Rendering errors leave the placeholder; the page is still usable.
      } finally {
        this.pending.delete(page);
      }
    });
    pump();
  }

  private async render(number: number): Promise<string> {
    const page = await this.doc.getPage(number);
    const base = page.getViewport({ scale: 1 });
    const viewport = page.getViewport({ scale: RENDER_WIDTH / base.width });
    const canvas = document.createElement("canvas");
    canvas.width = Math.ceil(viewport.width);
    canvas.height = Math.ceil(viewport.height);
    await page.render({ canvas, viewport }).promise;
    page.cleanup();
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.75));
    if (!blob) throw new Error("Could not render page");
    return URL.createObjectURL(blob);
  }

  close() {
    this.closed = true;
    this.urls.forEach((url) => URL.revokeObjectURL(url));
    this.urls.clear();
    void this.doc.loadingTask.destroy();
  }
}
