"use client";

import { useCallback, useEffect, useRef, useState, type CSSProperties, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";
import type { PDFDocumentProxy } from "pdfjs-dist";
import { download, loadPdf, usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import { usePageSizes, type PageSize } from "./edit-shared";
import styles from "./fill-sign.module.css";

/**
 * Fill & sign: click on a page to add text, dates, ticks, crosses, lines, images and signatures.
 * Items are kept in fractions of the page as displayed (top-left origin), the same convention as
 * `doctools pdf place`, so rotated and cropped pages need no special handling here.
 */

type Kind = "text" | "date" | "check" | "cross" | "line" | "image";
type Tool = Exclude<Kind, "image"> | "signature" | "image" | "place-image" | null;
type Family = "helvetica" | "times" | "courier";

type Item = {
  id: number;
  page: number;
  type: Kind;
  x: number;
  y: number;
  w: number;
  h: number;
  text: string;
  size: number;
  font: Family;
  bold: boolean;
  color: string;
  width: number;
  image?: string;
};

type Picture = { blob: Blob; url: string; aspect: number };

const FAMILIES: Record<Family, string> = {
  helvetica: "Helvetica, Arial, sans-serif",
  times: "'Times New Roman', Times, serif",
  courier: "'Courier New', Courier, monospace",
};
const LINE_HEIGHT = 1.2;
const MAX_WIDTH = 900;
const FALLBACK: PageSize = { width: 612, height: 792 };
const TOOLS: { tool: Tool; label: string; hint: string }[] = [
  { tool: "text", label: "Text", hint: "Click on a page to type" },
  { tool: "date", label: "Date", hint: "Click on a page to add today's date" },
  { tool: "check", label: "Tick", hint: "Click on boxes to tick them; Esc to stop" },
  { tool: "cross", label: "Cross", hint: "Click on boxes to cross them; Esc to stop" },
  { tool: "line", label: "Line", hint: "Click where the line should start" },
  { tool: "signature", label: "Signature", hint: "" },
  { tool: "image", label: "Image", hint: "" },
];

// Characters the standard PDF fonts can draw (Windows-1252).
const CP1252_EXTRA = new Set("€‚ƒ„…†‡ˆ‰Š‹ŒŽ‘’“”•–—˜™š›œžŸ");
function badCharacter(text: string): string | null {
  for (const ch of text.replace(/\n/g, "")) {
    const code = ch.codePointAt(0)!;
    if (code <= 0x7f || (code >= 0xa0 && code <= 0xff) || CP1252_EXTRA.has(ch)) continue;
    return ch;
  }
  return null;
}

function today(): string {
  // Some locales add direction marks or non-Latin digits the PDF fonts can't draw.
  const local = new Date().toLocaleDateString().replace(/[‎‏؜]/g, "");
  return badCharacter(local) ? new Date().toISOString().slice(0, 10) : local;
}

let context: CanvasRenderingContext2D | null = null;
/** Size of a text item in points (width of the longest line, height of all lines). */
function textBox(item: Item): { w: number; h: number } {
  const lines = item.text.split("\n");
  if (!context && typeof document !== "undefined") context = document.createElement("canvas").getContext("2d");
  let width = 0;
  for (const line of lines) {
    if (context) {
      context.font = `${item.bold ? "bold " : ""}100px ${FAMILIES[item.font]}`;
      width = Math.max(width, (context.measureText(line).width / 100) * item.size);
    } else width = Math.max(width, line.length * 0.6 * item.size);
  }
  return { w: Math.max(width, item.size * 0.5), h: lines.length * LINE_HEIGHT * item.size };
}

const clamp = (value: number, low: number, high: number) => Math.min(Math.max(value, low), Math.max(low, high));
const isText = (item: Item) => item.type === "text" || item.type === "date";

/** Fractions of the page covered by the item (text sizes come from the font metrics). */
function extent(item: Item, page: PageSize): { w: number; h: number } {
  if (isText(item)) {
    const box = textBox(item);
    return { w: box.w / page.width, h: box.h / page.height };
  }
  return { w: item.w, h: item.h };
}

// ---------- Rendering pages large, on demand ----------

type Job = () => Promise<void>;
const jobs: Job[] = [];
let active = 0;
function pump() {
  while (active < 2 && jobs.length) {
    const job = jobs.pop()!;
    active++;
    void job().finally(() => {
      active--;
      pump();
    });
  }
}

async function renderPage(doc: PDFDocumentProxy, number: number, cssWidth: number): Promise<string> {
  const page = await doc.getPage(number);
  const base = page.getViewport({ scale: 1 });
  const pixels = cssWidth * Math.min(window.devicePixelRatio || 1, 2);
  const viewport = page.getViewport({ scale: pixels / base.width });
  const canvas = document.createElement("canvas");
  canvas.width = Math.ceil(viewport.width);
  canvas.height = Math.ceil(viewport.height);
  await page.render({ canvas, viewport }).promise;
  page.cleanup();
  const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.85));
  if (!blob) throw new Error("Could not render page");
  return URL.createObjectURL(blob);
}

/** A page image that is rendered when it comes near the screen and dropped when it is far away. */
function PageImage({ doc, number, width }: { doc: PDFDocumentProxy | null; number: number; width: number }) {
  const ref = useRef<HTMLDivElement>(null);
  const [url, setUrl] = useState<string | null>(null);
  const [near, setNear] = useState(false);
  const rendered = useRef(0);
  const current = useRef<string | null>(null);
  current.current = url;

  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    const observer = new IntersectionObserver((entries) => setNear(entries.some((e) => e.isIntersecting)), { rootMargin: "1500px 0px" });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!near || !doc || width <= 0) return;
    // Re-render only when the page gets noticeably wider than the image we have.
    if (url && rendered.current >= width * 0.9) return;
    let cancelled = false;
    jobs.push(async () => {
      if (cancelled) return;
      try {
        const next = await renderPage(doc, number, width);
        if (cancelled) return URL.revokeObjectURL(next);
        rendered.current = width;
        setUrl((old) => {
          if (old) URL.revokeObjectURL(old);
          return next;
        });
      } catch {
        // Leave the placeholder; items can still be placed.
      }
    });
    pump();
    return () => {
      cancelled = true;
    };
  }, [near, doc, number, width]);

  // Free far-away pages so long documents don't pile up images.
  useEffect(() => {
    if (near || !url) return;
    const timer = setTimeout(() => {
      URL.revokeObjectURL(url);
      rendered.current = 0;
      setUrl(null);
    }, 2000);
    return () => clearTimeout(timer);
  }, [near, url]);

  useEffect(() => () => {
    if (current.current) URL.revokeObjectURL(current.current);
  }, []);

  return (
    <div ref={ref} className={styles.image}>
      {url ? <img src={url} alt="" draggable={false} /> : <span className={styles.placeholder} />}
    </div>
  );
}

// ---------- One placed item ----------

type Drag = { id: number; mode: "move" | "resize"; startX: number; startY: number; rect: DOMRect; item: Item };

function ItemBox({
  item,
  page,
  scale,
  picture,
  selected,
  editing,
  onPointerDown,
  onChange,
  onRemove,
  onEdit,
  onStopEditing,
}: {
  item: Item;
  page: PageSize;
  scale: number;
  picture?: Picture;
  selected: boolean;
  editing: boolean;
  onPointerDown: (event: ReactPointerEvent, item: Item, mode: Drag["mode"]) => void;
  onChange: (patch: Partial<Item>) => void;
  onRemove: () => void;
  onEdit: () => void;
  onStopEditing: () => void;
}) {
  const { w, h } = extent(item, page);
  const line = item.type === "line";
  const style: CSSProperties = {
    left: `${item.x * 100}%`,
    top: `${item.y * 100}%`,
    width: `${w * 100}%`,
    height: line ? undefined : `${h * 100}%`,
  };
  const textStyle: CSSProperties = {
    fontFamily: FAMILIES[item.font],
    fontWeight: item.bold ? 700 : 400,
    fontSize: item.size * scale,
    lineHeight: LINE_HEIGHT,
    color: item.color,
  };
  const pixelW = w * page.width * scale;
  const pixelH = h * page.height * scale;
  const stroke = Math.max(1, 0.12 * Math.min(pixelW, pixelH));

  let body: ReactNode = null;
  if (isText(item)) {
    body = editing ? (
      <textarea
        className={styles.textarea}
        style={textStyle}
        value={item.text}
        autoFocus
        wrap="off"
        spellCheck={false}
        aria-label="Text"
        onChange={(event) => onChange({ text: event.target.value })}
        onBlur={onStopEditing}
        onKeyDown={(event) => {
          if (event.key === "Escape") (event.target as HTMLTextAreaElement).blur();
          event.stopPropagation();
        }}
      />
    ) : (
      <div className={styles.text} style={textStyle}>{item.text}</div>
    );
  } else if (item.type === "check" || item.type === "cross") {
    body = (
      <svg className={styles.mark} viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden>
        <g fill="none" stroke={item.color} strokeWidth={stroke} strokeLinecap="round" strokeLinejoin="round" vectorEffect="non-scaling-stroke">
          {item.type === "check" ? (
            <polyline points="12,48 40,82 88,15" vectorEffect="non-scaling-stroke" />
          ) : (
            <>
              <line x1="15" y1="15" x2="85" y2="85" vectorEffect="non-scaling-stroke" />
              <line x1="15" y1="85" x2="85" y2="15" vectorEffect="non-scaling-stroke" />
            </>
          )}
        </g>
      </svg>
    );
  } else if (line) {
    body = <span className={styles.rule} style={{ borderTopWidth: Math.max(1, item.width * scale), borderTopColor: item.color }} />;
  } else if (picture) {
    body = <img src={picture.url} alt="" draggable={false} className={styles.picture} />;
  }

  return (
    <div
      className={`${styles.item}${selected ? ` ${styles.selected}` : ""}${line ? ` ${styles.lineItem}` : ""}${editing ? ` ${styles.editing}` : ""}`}
      style={style}
      data-item
      onPointerDown={(event) => {
        if ((event.target as HTMLElement).tagName === "TEXTAREA") return;
        onPointerDown(event, item, "move");
      }}
      onDoubleClick={() => isText(item) && onEdit()}
    >
      {body}
      {selected && !editing && (
        <>
          <span
            className={styles.handle}
            title="Drag to resize"
            onPointerDown={(event) => {
              event.stopPropagation();
              onPointerDown(event, item, "resize");
            }}
          />
          <button
            className={styles.remove}
            aria-label="Remove"
            title="Remove (Delete)"
            onPointerDown={(event) => event.stopPropagation()}
            onClick={onRemove}
          >
            ×
          </button>
        </>
      )}
    </div>
  );
}

// ---------- The screen ----------

const SIGNATURE_KEY = "doctools:fill-sign:signature";

export default function FillSignTool() {
  const preview = usePdfPreview(() => {
    setItems([]);
    setSelected(null);
    setTool(null);
  });
  const { file, total, password, setStatus } = preview;
  const sizes = usePageSizes(preview);
  const [doc, setDoc] = useState<PDFDocumentProxy | null>(null);
  const [items, setItems] = useState<Item[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [editing, setEditing] = useState<number | null>(null);
  const [tool, setTool] = useState<Tool>(null);
  const [pictures, setPictures] = useState<Record<string, Picture>>({});
  const [pending, setPending] = useState<string | null>(null);
  const [dialog, setDialog] = useState(false);
  const [busy, setBusy] = useState(false);
  const [width, setWidth] = useState(0);
  const column = useRef<HTMLDivElement>(null);
  const imageInput = useRef<HTMLInputElement>(null);
  const drag = useRef<Drag | null>(null);
  const lastDown = useRef<{ id: number; time: number }>({ id: 0, time: 0 });
  const nextId = useRef(1);
  // Style used for the next text item: the last one the user chose.
  const textStyle = useRef<Pick<Item, "size" | "font" | "bold" | "color">>({ size: 12, font: "helvetica", bold: false, color: "#000000" });

  // A second copy of the document for large page images (thumbnails stay with usePdfPreview).
  useEffect(() => {
    setDoc(null);
    if (!file || !total) return;
    let cancelled = false;
    let loaded: PDFDocumentProxy | null = null;
    void (async () => {
      loaded = await loadPdf(await file.arrayBuffer(), password || undefined);
      if (cancelled) void loaded.loadingTask.destroy();
      else setDoc(loaded);
    })().catch(() => setStatus({ kind: "error", text: "Could not render this PDF" }));
    return () => {
      cancelled = true;
      if (loaded) void loaded.loadingTask.destroy();
    };
  }, [file, total, password, setStatus]);

  useEffect(() => {
    const element = column.current;
    if (!element) return;
    const observer = new ResizeObserver(() => setWidth(Math.min(MAX_WIDTH, element.clientWidth)));
    observer.observe(element);
    return () => observer.disconnect();
  }, [total]);

  const allPictures = useRef(pictures);
  allPictures.current = pictures;
  useEffect(() => () => Object.values(allPictures.current).forEach((p) => URL.revokeObjectURL(p.url)), []);

  const sizeOf = useCallback((page: number) => sizes[page - 1] ?? FALLBACK, [sizes]);
  const update = useCallback((id: number, patch: Partial<Item>) => {
    setItems((current) => current.map((item) => (item.id === id ? { ...item, ...patch } : item)));
  }, []);
  const remove = useCallback((id: number) => {
    setItems((current) => current.filter((item) => item.id !== id));
    setSelected((current) => (current === id ? null : current));
    setEditing((current) => (current === id ? null : current));
  }, []);

  const selectedItem = items.find((item) => item.id === selected) ?? null;

  // Keyboard: Delete removes, arrows nudge (Shift for bigger steps), Esc drops the tool or selection.
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      const target = event.target;
      if (dialog || (target instanceof Element && target.closest("input, textarea, select, [contenteditable='true']"))) return;
      // Enter and Space still press a focused button (e.g. the tool last clicked).
      const onButton = target instanceof HTMLButtonElement;
      if (event.key === "Escape") {
        if (tool) setTool(null);
        else setSelected(null);
        return;
      }
      if (!selectedItem) return;
      if (event.key === "Delete" || event.key === "Backspace") {
        event.preventDefault();
        remove(selectedItem.id);
        return;
      }
      if (event.key === "Enter" && !onButton && isText(selectedItem)) {
        event.preventDefault();
        setEditing(selectedItem.id);
        return;
      }
      const step = event.shiftKey ? 0.01 : 0.002;
      const moves: Record<string, [number, number]> = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
      const move = moves[event.key];
      if (!move) return;
      event.preventDefault();
      const page = sizeOf(selectedItem.page);
      const { w, h } = extent(selectedItem, page);
      update(selectedItem.id, {
        x: clamp(selectedItem.x + move[0], 0, 1 - w),
        y: clamp(selectedItem.y + move[1], 0, 1 - h),
      });
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selectedItem, tool, dialog, remove, update, sizeOf]);

  function newItem(page: number, type: Kind, x: number, y: number, extra: Partial<Item> = {}): Item {
    return { id: nextId.current++, page, type, x, y, w: 0, h: 0, text: "", width: 1.5, ...textStyle.current, ...extra };
  }

  function placeAt(page: number, fx: number, fy: number) {
    const size = sizeOf(page);
    let item: Item | null = null;
    if (tool === "text" || tool === "date") {
      const style = textStyle.current;
      const text = tool === "date" ? today() : "";
      item = newItem(page, tool, fx, fy - (0.6 * style.size) / size.height, { text });
    } else if (tool === "check" || tool === "cross") {
      const side = 14;
      const w = side / size.width;
      const h = side / size.height;
      item = newItem(page, tool, fx - w / 2, fy - h / 2, { w, h, color: "#000000" });
    } else if (tool === "line") {
      item = newItem(page, "line", fx, fy, { w: Math.min(120 / size.width, 1 - fx), h: 0, color: "#000000" });
    } else if (tool === "place-image" && pending && pictures[pending]) {
      const picture = pictures[pending];
      const points = Math.min(180, size.width * 0.4, size.height * 0.3 * picture.aspect);
      const w = points / size.width;
      const h = points / picture.aspect / size.height;
      item = newItem(page, "image", fx - w / 2, fy - h / 2, { w, h, image: pending });
    }
    if (!item) return;
    const { w, h } = extent(item, size);
    item.x = clamp(item.x, 0, 1 - w);
    item.y = clamp(item.y, 0, 1 - h);
    setItems((current) => [...current, item!]);
    setSelected(item.id);
    if (tool === "text") setEditing(item.id);
    if (tool !== "check" && tool !== "cross") setTool(null);
  }

  function onPagePointerDown(event: ReactPointerEvent<HTMLDivElement>, page: number) {
    if ((event.target as HTMLElement).closest("[data-item]")) return;
    if (!tool || tool === "signature" || tool === "image") {
      setSelected(null);
      return;
    }
    event.preventDefault();
    const rect = event.currentTarget.getBoundingClientRect();
    placeAt(page, (event.clientX - rect.left) / rect.width, (event.clientY - rect.top) / rect.height);
  }

  function startDrag(event: ReactPointerEvent, item: Item, mode: Drag["mode"]) {
    if (event.button !== 0) return;
    event.preventDefault();
    setSelected(item.id);
    if (editing !== item.id) setEditing(null);
    // Double-click (or double-tap) on text edits it.
    const now = Date.now();
    const twice = mode === "move" && lastDown.current.id === item.id && now - lastDown.current.time < 400;
    lastDown.current = { id: item.id, time: twice ? 0 : now };
    if (twice && isText(item)) {
      setEditing(item.id);
      return;
    }
    const layer = (event.currentTarget as HTMLElement).closest(`.${styles.layer}`) as HTMLElement | null;
    if (!layer) return;
    drag.current = { id: item.id, mode, startX: event.clientX, startY: event.clientY, rect: layer.getBoundingClientRect(), item };
    (event.currentTarget as HTMLElement).setPointerCapture(event.pointerId);
    const target = event.currentTarget as HTMLElement;
    const move = (e: PointerEvent) => onDrag(e);
    const up = () => {
      drag.current = null;
      target.removeEventListener("pointermove", move);
      target.removeEventListener("pointerup", up);
      target.removeEventListener("pointercancel", up);
    };
    target.addEventListener("pointermove", move);
    target.addEventListener("pointerup", up);
    target.addEventListener("pointercancel", up);
  }

  function onDrag(event: PointerEvent) {
    const current = drag.current;
    if (!current) return;
    const { item, rect } = current;
    const dx = (event.clientX - current.startX) / rect.width;
    const dy = (event.clientY - current.startY) / rect.height;
    const page = sizeOf(item.page);
    const { w, h } = extent(item, page);
    if (current.mode === "move") {
      update(item.id, { x: clamp(item.x + dx, 0, 1 - w), y: clamp(item.y + dy, 0, 1 - h) });
      return;
    }
    if (isText(item)) {
      // Resizing text scales the font.
      const ratio = Math.max((w + dx) / w, (h + dy) / h);
      const size = clamp(Math.round(item.size * ratio * 2) / 2, 4, 200);
      update(item.id, { size });
      textStyle.current = { ...textStyle.current, size };
    } else if (item.type === "line") {
      update(item.id, { w: clamp(w + dx, 0.01, 1 - item.x) });
    } else if (item.type === "image") {
      // Keep the picture's proportions.
      const aspect = (w * page.width) / (h * page.height);
      let nextW = clamp(w + dx, 0.02, 1 - item.x);
      let nextH = (nextW * page.width) / aspect / page.height;
      if (item.y + nextH > 1) {
        nextH = 1 - item.y;
        nextW = (nextH * page.height * aspect) / page.width;
      }
      update(item.id, { w: nextW, h: nextH });
    } else {
      update(item.id, { w: clamp(w + dx, 0.005, 1 - item.x), h: clamp(h + dy, 0.005, 1 - item.y) });
    }
  }

  async function addPicture(blob: Blob): Promise<string> {
    const url = URL.createObjectURL(blob);
    const aspect = await new Promise<number>((resolve, reject) => {
      const probe = new Image();
      probe.onload = () => resolve(probe.naturalWidth / Math.max(1, probe.naturalHeight));
      probe.onerror = () => reject(new Error("That image could not be read"));
      probe.src = url;
    });
    const key = `p${nextId.current++}`;
    setPictures((current) => ({ ...current, [key]: { blob, url, aspect } }));
    return key;
  }

  async function placePicture(blob: Blob, hint: string) {
    try {
      const key = await addPicture(blob);
      setPending(key);
      setTool("place-image");
      setStatus({ kind: "info", text: hint });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    }
  }

  function chooseTool(next: Tool) {
    setEditing(null);
    if (next === "signature") return setDialog(true);
    if (next === "image") return imageInput.current?.click();
    setTool(tool === next ? null : next);
    setStatus(null);
  }

  function setStyle(patch: Partial<Item>) {
    if (!selectedItem) return;
    update(selectedItem.id, patch);
    if (isText(selectedItem)) {
      const { size, font, bold, color } = { ...selectedItem, ...patch };
      textStyle.current = { size, font, bold, color };
    }
  }

  async function save() {
    if (!file) return;
    const kept = items.filter((item) => !isText(item) || item.text.trim());
    if (!kept.length) return setStatus({ kind: "error", text: "Add something to a page first" });
    for (const item of kept) {
      const bad = isText(item) ? badCharacter(item.text) : null;
      if (bad) {
        setSelected(item.id);
        return setStatus({ kind: "error", text: `The character '${bad}' on page ${item.page} can't be drawn with the built-in PDF fonts` });
      }
    }
    setEditing(null);
    setBusy(true);
    setStatus({ kind: "info", text: "Saving…" });
    const form = new FormData();
    const uploads: string[] = [];
    const payload = kept.map((item) => {
      const page = sizeOf(item.page);
      const { w, h } = extent(item, page);
      const base = { page: item.page, type: item.type, x: item.x, y: item.y };
      if (isText(item)) {
        return { ...base, w: Math.min(w, 1 - item.x), h: Math.min(h, 1 - item.y), text: item.text, size: item.size, font: item.bold ? `${item.font}-bold` : item.font, color: item.color };
      }
      if (item.type === "line") return { ...base, w: item.w, h: 0, width: item.width, color: item.color };
      if (item.type === "image") {
        let index = uploads.indexOf(item.image!);
        if (index < 0) index = uploads.push(item.image!) - 1;
        return { ...base, w: item.w, h: item.h, image: index };
      }
      return { ...base, w: item.w, h: item.h, color: item.color };
    });
    uploads.forEach((key, i) => {
      const picture = pictures[key];
      form.append(`image${i}`, picture.blob, `image${i}.${picture.blob.type === "image/jpeg" ? "jpg" : "png"}`);
    });
    form.append("items", JSON.stringify(payload));
    form.append("file", file);
    if (password) form.append("password", password);
    const name = `${file.name.replace(/\.pdf$/i, "")}-signed.pdf`;
    try {
      const response = await fetch("/api/pdf/fill-sign", { method: "POST", body: form });
      const summary = decodeURIComponent(response.headers.get("X-Doctools-Summary") ?? "");
      await download(response, name);
      setStatus({ kind: "ok", text: `Saved ${name} (${summary || `placed ${payload.length} items`})` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    }
    setBusy(false);
  }

  const hint =
    tool === "place-image" ? "Click on a page to place it" : TOOLS.find((t) => t.tool === tool)?.hint ?? (items.length ? "Drag to move, drag the corner to resize, double-click text to edit" : "Choose what to add, then click on a page");
  const pages = Array.from({ length: total }, (_, i) => i + 1);

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <div className={styles.workspace}>
          <div className={styles.bar}>
            <div className={styles.tools} role="toolbar" aria-label="Add to the page">
              {TOOLS.map(({ tool: value, label }) => (
                <button
                  key={label}
                  aria-pressed={tool === value}
                  className={tool === value ? styles.active : ""}
                  onClick={() => chooseTool(value)}
                >
                  {label}
                </button>
              ))}
              <span className={styles.spacer} />
              <button className="primary" disabled={busy || !items.length} onClick={save}>
                {busy ? "Saving…" : "Save PDF"}
              </button>
            </div>

            <div className={styles.options}>
              {selectedItem && isText(selectedItem) ? (
                <>
                  <select aria-label="Font" value={selectedItem.font} onChange={(e) => setStyle({ font: e.target.value as Family })}>
                    <option value="helvetica">Helvetica</option>
                    <option value="times">Times</option>
                    <option value="courier">Courier</option>
                  </select>
                  <label className={styles.option}>
                    <input type="checkbox" checked={selectedItem.bold} onChange={(e) => setStyle({ bold: e.target.checked })} />
                    Bold
                  </label>
                  <label className={styles.option}>
                    Size
                    <input
                      type="number"
                      min={4}
                      max={200}
                      step={0.5}
                      value={selectedItem.size}
                      onChange={(e) => {
                        const size = Number(e.target.value);
                        if (size >= 4 && size <= 200) setStyle({ size });
                      }}
                    />
                    pt
                  </label>
                  <label className={styles.option}>
                    Colour
                    <input type="color" value={selectedItem.color} onChange={(e) => setStyle({ color: e.target.value })} />
                  </label>
                  <button className="link-button" onClick={() => setEditing(selectedItem.id)}>Edit text</button>
                </>
              ) : selectedItem && selectedItem.type !== "image" ? (
                <>
                  <label className={styles.option}>
                    Colour
                    <input type="color" value={selectedItem.color} onChange={(e) => setStyle({ color: e.target.value })} />
                  </label>
                  {selectedItem.type === "line" && (
                    <label className={styles.option}>
                      Thickness
                      <input type="number" min={0.25} max={20} step={0.25} value={selectedItem.width} onChange={(e) => {
                        const value = Number(e.target.value);
                        if (value > 0 && value <= 20) setStyle({ width: value });
                      }} />
                      pt
                    </label>
                  )}
                </>
              ) : null}
              {selectedItem && (
                <button className="link-button" onClick={() => remove(selectedItem.id)}>Remove</button>
              )}
              <span className={styles.hint}>{hint}</span>
            </div>
          </div>

          <div ref={column} className={`${styles.column}${tool && tool !== "signature" && tool !== "image" ? ` ${styles.placing}` : ""}`}>
            {width > 0 &&
              pages.map((number) => {
                const size = sizeOf(number);
                const scale = width / size.width;
                return (
                  <figure key={number} className={styles.page}>
                    <div className={styles.frame} style={{ width, height: size.height * scale }}>
                      <PageImage doc={doc} number={number} width={width} />
                      <div className={styles.layer} onPointerDown={(event) => onPagePointerDown(event, number)}>
                        {items
                          .filter((item) => item.page === number)
                          .map((item) => (
                            <ItemBox
                              key={item.id}
                              item={item}
                              page={size}
                              scale={scale}
                              picture={item.image ? pictures[item.image] : undefined}
                              selected={selected === item.id}
                              editing={editing === item.id}
                              onPointerDown={startDrag}
                              onChange={(patch) => update(item.id, patch)}
                              onRemove={() => remove(item.id)}
                              onEdit={() => setEditing(item.id)}
                              onStopEditing={() => {
                                setEditing(null);
                                setItems((current) => current.filter((i) => i.id !== item.id || i.text.trim()));
                              }}
                            />
                          ))}
                      </div>
                    </div>
                    <figcaption className={styles.caption}>Page {number} of {total}</figcaption>
                  </figure>
                );
              })}
          </div>
        </div>
      )}

      <input
        ref={imageInput}
        type="file"
        accept="image/png,image/jpeg"
        hidden
        onChange={(event) => {
          const picked = event.target.files?.[0];
          event.target.value = "";
          if (!picked) return;
          if (!/^image\/(png|jpeg)$/.test(picked.type)) return setStatus({ kind: "error", text: "Choose a PNG or JPG image" });
          void placePicture(picked, "Click on a page to place the image");
        }}
      />

      {dialog && (
        <SignatureDialog
          storageKey={SIGNATURE_KEY}
          onCancel={() => setDialog(false)}
          onDone={(blob) => {
            setDialog(false);
            void placePicture(blob, "Click on a page to place your signature");
          }}
        />
      )}

      <StatusLine preview={preview} />
    </section>
  );
}

// ---------- Signature dialog ----------

type SignatureTab = "draw" | "type" | "upload";

const SCRIPTS = [
  "'Segoe Script', 'Brush Script MT', 'Lucida Handwriting', 'Apple Chancery', cursive",
  "'Lucida Handwriting', 'Segoe Print', 'Bradley Hand', cursive",
  "'Brush Script MT', 'Snell Roundhand', 'URW Chancery L', cursive",
];
const INKS: { value: string; label: string }[] = [
  { value: "#000000", label: "Black" },
  { value: "#1a3a8f", label: "Blue" },
];
const PAD_WIDTH = 520;
const PAD_HEIGHT = 190;

/** Copy of `source` cropped to its ink, recoloured to `ink` (unless null), as a transparent PNG. */
async function finish(source: HTMLCanvasElement, ink: string | null): Promise<Blob | null> {
  const ctx = source.getContext("2d");
  if (!ctx) return null;
  const { width, height } = source;
  const data = ctx.getImageData(0, 0, width, height).data;
  let x0 = width, y0 = height, x1 = -1, y1 = -1;
  for (let y = 0; y < height; y++) {
    for (let x = 0; x < width; x++) {
      if (data[(y * width + x) * 4 + 3] > 8) {
        if (x < x0) x0 = x;
        if (x > x1) x1 = x;
        if (y < y0) y0 = y;
        if (y > y1) y1 = y;
      }
    }
  }
  if (x1 < 0) return null;
  const pad = Math.round(Math.max(4, (y1 - y0) * 0.06));
  x0 = Math.max(0, x0 - pad);
  y0 = Math.max(0, y0 - pad);
  x1 = Math.min(width - 1, x1 + pad);
  y1 = Math.min(height - 1, y1 + pad);
  const out = document.createElement("canvas");
  out.width = x1 - x0 + 1;
  out.height = y1 - y0 + 1;
  const octx = out.getContext("2d")!;
  octx.drawImage(source, x0, y0, out.width, out.height, 0, 0, out.width, out.height);
  if (ink) {
    octx.globalCompositeOperation = "source-in";
    octx.fillStyle = ink;
    octx.fillRect(0, 0, out.width, out.height);
  }
  return new Promise((resolve) => out.toBlob(resolve, "image/png"));
}

function blobToDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(blob);
  });
}

function SignatureDialog({ storageKey, onCancel, onDone }: { storageKey: string; onCancel: () => void; onDone: (blob: Blob) => void }) {
  const [tab, setTab] = useState<SignatureTab>("draw");
  const [ink, setInk] = useState(INKS[0].value);
  const [name, setName] = useState("");
  const [script, setScript] = useState(0);
  const [upload, setUpload] = useState<File | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [drawn, setDrawn] = useState(false);
  const [error, setError] = useState("");
  const pad = useRef<HTMLCanvasElement>(null);
  const stroke = useRef<{ x: number; y: number }[] | null>(null);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && onCancel();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onCancel]);

  useEffect(() => {
    try {
      setSaved(localStorage.getItem(storageKey));
    } catch {
      setSaved(null);
    }
  }, [storageKey]);

  // Size the drawing pad for sharp lines on high-density screens.
  useEffect(() => {
    const canvas = pad.current;
    if (tab !== "draw" || !canvas) return;
    const ratio = Math.min(window.devicePixelRatio || 1, 3);
    canvas.width = PAD_WIDTH * ratio;
    canvas.height = PAD_HEIGHT * ratio;
    const ctx = canvas.getContext("2d")!;
    ctx.scale(ratio, ratio);
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.lineWidth = 2.6;
    ctx.strokeStyle = "#000000";
    setDrawn(false);
  }, [tab]);

  function point(event: PointerEvent | ReactPointerEvent): { x: number; y: number } {
    const rect = pad.current!.getBoundingClientRect();
    return { x: ((event.clientX - rect.left) / rect.width) * PAD_WIDTH, y: ((event.clientY - rect.top) / rect.height) * PAD_HEIGHT };
  }

  function onDown(event: ReactPointerEvent<HTMLCanvasElement>) {
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    const p = point(event);
    stroke.current = [p];
    const ctx = event.currentTarget.getContext("2d")!;
    // A dot for a single tap.
    ctx.beginPath();
    ctx.arc(p.x, p.y, ctx.lineWidth / 2, 0, Math.PI * 2);
    ctx.fillStyle = "#000000";
    ctx.fill();
    setDrawn(true);
  }

  function onMove(event: ReactPointerEvent<HTMLCanvasElement>) {
    const points = stroke.current;
    if (!points) return;
    const ctx = event.currentTarget.getContext("2d")!;
    const native = event.nativeEvent;
    const events = typeof native.getCoalescedEvents === "function" ? native.getCoalescedEvents() : [native];
    for (const e of events.length ? events : [native]) {
      const p = point(e);
      const last = points[points.length - 1];
      if (Math.hypot(p.x - last.x, p.y - last.y) < 0.8) continue;
      points.push(p);
      // Smooth curve through the midpoints of successive segments.
      const n = points.length;
      const a = points[Math.max(0, n - 3)];
      const b = points[n - 2];
      const c = points[n - 1];
      ctx.beginPath();
      ctx.moveTo((a.x + b.x) / 2, (a.y + b.y) / 2);
      ctx.quadraticCurveTo(b.x, b.y, (b.x + c.x) / 2, (b.y + c.y) / 2);
      ctx.stroke();
    }
  }

  function onUp() {
    stroke.current = null;
  }

  function clear() {
    const canvas = pad.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d")!;
    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.restore();
    setDrawn(false);
  }

  async function typed(): Promise<Blob | null> {
    if (!name.trim()) return null;
    if (document.fonts?.ready) await document.fonts.ready;
    const canvas = document.createElement("canvas");
    const size = 120;
    const ctx = canvas.getContext("2d")!;
    ctx.font = `${size}px ${SCRIPTS[script]}`;
    const width = Math.ceil(ctx.measureText(name.trim()).width + size);
    canvas.width = width;
    canvas.height = Math.ceil(size * 2);
    ctx.font = `${size}px ${SCRIPTS[script]}`;
    ctx.textBaseline = "middle";
    ctx.fillStyle = "#000000";
    ctx.fillText(name.trim(), size / 2, canvas.height / 2);
    return finish(canvas, ink);
  }

  async function confirm() {
    setError("");
    let blob: Blob | null = null;
    if (tab === "draw") blob = pad.current && drawn ? await finish(pad.current, ink) : null;
    else if (tab === "type") blob = await typed();
    else blob = upload;
    if (!blob) {
      setError(tab === "draw" ? "Draw your signature first" : tab === "type" ? "Type your name first" : "Choose an image first");
      return;
    }
    if (blob.size < 1_500_000) {
      try {
        localStorage.setItem(storageKey, await blobToDataUrl(blob));
      } catch {
        // Storage full or blocked: the signature is still used, just not remembered.
      }
    }
    onDone(blob);
  }

  async function applySaved() {
    if (!saved) return;
    try {
      onDone(await (await fetch(saved)).blob());
    } catch {
      setError("The saved signature could not be read");
    }
  }

  return (
    <div className={styles.backdrop} onPointerDown={(e) => e.target === e.currentTarget && onCancel()}>
      <div
        className={styles.dialog}
        role="dialog"
        aria-modal="true"
        aria-labelledby="signature-title"
      >
        <h2 id="signature-title" className={styles.dialogTitle}>Your signature</h2>

        {saved && (
          <div className={styles.saved}>
            <img src={saved} alt="Saved signature" />
            <button onClick={applySaved}>Use this signature</button>
            <button
              className="link-button"
              onClick={() => {
                try {
                  localStorage.removeItem(storageKey);
                } catch {
                  // ignore
                }
                setSaved(null);
              }}
            >
              Forget it
            </button>
          </div>
        )}

        <div className="segmented" role="tablist" aria-label="How to sign">
          {(["draw", "type", "upload"] as SignatureTab[]).map((value) => (
            <button key={value} role="tab" aria-selected={tab === value} className={tab === value ? "active" : ""} onClick={() => setTab(value)}>
              {value === "draw" ? "Draw" : value === "type" ? "Type" : "Upload"}
            </button>
          ))}
        </div>

        {tab === "draw" && (
          <div className={styles.padWrap}>
            <canvas
              ref={pad}
              className={styles.pad}
              style={{ aspectRatio: `${PAD_WIDTH} / ${PAD_HEIGHT}` }}
              onPointerDown={onDown}
              onPointerMove={onMove}
              onPointerUp={onUp}
              onPointerCancel={onUp}
              aria-label="Draw your signature here"
            />
            <div className={styles.padFoot}>
              <span className={styles.hint}>Sign with your mouse, finger or pen</span>
              <button className="link-button" onClick={clear} disabled={!drawn}>Clear</button>
            </div>
          </div>
        )}

        {tab === "type" && (
          <div className={styles.typeTab}>
            <input type="text" className={styles.nameInput} value={name} placeholder="Your name" maxLength={60} autoFocus onChange={(e) => setName(e.target.value)} />
            <div className={styles.scripts} role="radiogroup" aria-label="Style">
              {SCRIPTS.map((stack, i) => (
                <button
                  key={stack}
                  role="radio"
                  aria-checked={script === i}
                  className={script === i ? styles.active : ""}
                  style={{ fontFamily: stack, color: ink }}
                  onClick={() => setScript(i)}
                >
                  {name.trim() || "Your name"}
                </button>
              ))}
            </div>
          </div>
        )}

        {tab === "upload" && (
          <div className={styles.uploadTab}>
            <input type="file" accept="image/png,image/jpeg" onChange={(e) => {
              const picked = e.target.files?.[0] ?? null;
              setUpload(picked && /^image\/(png|jpeg)$/.test(picked.type) ? picked : null);
              if (picked && !/^image\/(png|jpeg)$/.test(picked.type)) setError("Choose a PNG or JPG image");
            }} />
            <p className={styles.hint}>A PNG with a transparent background looks best.</p>
          </div>
        )}

        {tab !== "upload" && (
          <div className={styles.inks} role="radiogroup" aria-label="Ink">
            <span className={styles.hint}>Ink</span>
            {INKS.map(({ value, label }) => (
              <label key={value} className={styles.option}>
                <input type="radio" name="ink" checked={ink === value} onChange={() => setInk(value)} />
                {label}
              </label>
            ))}
          </div>
        )}

        {error && <p className="status error">{error}</p>}

        <div className={styles.dialogActions}>
          <button onClick={onCancel}>Cancel</button>
          <button className="primary" onClick={confirm}>Use signature</button>
        </div>
      </div>
    </div>
  );
}
