"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import type { PDFDocumentProxy } from "pdfjs-dist";
import { download, loadPdf, usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import { outputName, usePageSizes, type PageSize } from "./edit-shared";
import styles from "./redact.module.css";

/** A rectangle in fractions of the visible page, from the top left. */
type Rect = { x: number; y: number; w: number; h: number };
type Drawn = Rect & { id: number; page: number };
type Match = { id: number; page: number; kind: string; text: string; boxes: Rect[]; checked: boolean };
type FindResponse = {
  pages: number;
  matches: { page: number; kind: string; text: string; boxes: Rect[] }[];
  no_text_pages: number[];
};

const SUMMARY_HEADER = "X-Doctools-Summary";
const RENDER_WIDTH = 1100;
const MIN_SIZE = 0.004;

const KINDS: { kind: string; label: string; on: boolean }[] = [
  { kind: "email", label: "Email addresses", on: true },
  { kind: "phone", label: "Phone numbers", on: true },
  { kind: "card", label: "Card numbers", on: true },
  { kind: "iban", label: "Bank accounts (IBAN)", on: true },
  { kind: "ssn", label: "US social security numbers", on: true },
  { kind: "date", label: "Dates", on: false },
  { kind: "url", label: "Web addresses", on: false },
];
const GROUP_NAMES: Record<string, string> = {
  email: "Email addresses",
  phone: "Phone numbers",
  card: "Card numbers",
  iban: "Bank accounts",
  ssn: "Social security numbers",
  date: "Dates",
  url: "Web addresses",
  term: "Your search terms",
  regex: "Pattern matches",
};

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
const clamp = (v: number, lo = 0, hi = 1) => Math.min(hi, Math.max(lo, v));

/** "page 2" / "pages 1-3, 5". */
function where(pages: number[]): string {
  const parts: [number, number][] = [];
  for (const n of [...pages].sort((a, b) => a - b)) {
    const last = parts[parts.length - 1];
    if (last && last[1] === n - 1) last[1] = n;
    else parts.push([n, n]);
  }
  const text = parts.map(([a, b]) => (a === b ? `${a}` : `${a}-${b}`)).join(", ");
  return `${pages.length === 1 ? "Page" : "Pages"} ${text}`;
}

/** Large page images, rendered one at a time when a page comes near the screen. */
function usePageImages(file: File | null, password: string, total: number) {
  const [urls, setUrls] = useState<Record<number, string>>({});
  const doc = useRef<Promise<PDFDocumentProxy> | null>(null);
  const requested = useRef(new Set<number>());
  const chain = useRef<Promise<void>>(Promise.resolve());
  const made = useRef<string[]>([]);

  useEffect(() => {
    setUrls({});
    requested.current = new Set();
    if (!file || !total) return;
    const loading = file.arrayBuffer().then((bytes) => loadPdf(bytes, password || undefined));
    doc.current = loading;
    return () => {
      doc.current = null;
      void loading.then((d) => d.loadingTask.destroy()).catch(() => undefined);
      made.current.forEach((url) => URL.revokeObjectURL(url));
      made.current = [];
    };
  }, [file, password, total]);

  const request = useCallback((number: number) => {
    const loading = doc.current;
    if (!loading || requested.current.has(number)) return;
    requested.current.add(number);
    chain.current = chain.current.then(async () => {
      if (doc.current !== loading) return;
      try {
        const pdf = await loading;
        const page = await pdf.getPage(number);
        const base = page.getViewport({ scale: 1 });
        const viewport = page.getViewport({ scale: RENDER_WIDTH / base.width });
        const canvas = document.createElement("canvas");
        canvas.width = Math.ceil(viewport.width);
        canvas.height = Math.ceil(viewport.height);
        await page.render({ canvas, viewport }).promise;
        page.cleanup();
        const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.85));
        if (!blob || doc.current !== loading) return;
        const url = URL.createObjectURL(blob);
        made.current.push(url);
        setUrls((current) => ({ ...current, [number]: url }));
      } catch {
        requested.current.delete(number);
      }
    });
  }, []);

  return { urls, request };
}

type Drag =
  | { kind: "draw"; page: number; startX: number; startY: number; id: number }
  | { kind: "move"; id: number; startX: number; startY: number; orig: Drawn }
  | { kind: "resize"; id: number; corner: "nw" | "ne" | "sw" | "se"; orig: Drawn };

/** One page with its boxes. Drawing, moving and resizing are done with pointer events. */
function PageView({
  number,
  size,
  src,
  onVisible,
  drawing,
  drawn,
  matchBoxes,
  selected,
  onSelect,
  onChange,
  onAdd,
  onDelete,
  register,
}: {
  number: number;
  size?: PageSize;
  src?: string;
  onVisible: () => void;
  drawing: boolean;
  drawn: Drawn[];
  matchBoxes: Rect[];
  selected: number | null;
  onSelect: (id: number | null) => void;
  onChange: (box: Drawn) => void;
  onAdd: (box: Drawn) => void;
  onDelete: (id: number) => void;
  register: (page: number, node: HTMLElement | null) => void;
}) {
  const surface = useRef<HTMLDivElement>(null);
  const [drag, setDrag] = useState<Drag | null>(null);
  const [draft, setDraft] = useState<Drawn | null>(null);
  const visible = useRef(onVisible);
  visible.current = onVisible;

  useEffect(() => {
    if (src || !surface.current) return;
    const observer = new IntersectionObserver((entries) => entries.some((e) => e.isIntersecting) && visible.current(), {
      rootMargin: "800px 0px",
    });
    observer.observe(surface.current);
    return () => observer.disconnect();
  }, [src]);

  function point(event: ReactPointerEvent) {
    const rect = surface.current!.getBoundingClientRect();
    return { x: clamp((event.clientX - rect.left) / rect.width), y: clamp((event.clientY - rect.top) / rect.height) };
  }

  function start(event: ReactPointerEvent<HTMLDivElement>) {
    if (event.button !== 0 || !drawing) return;
    const p = point(event);
    const id = Date.now() + Math.random();
    surface.current!.setPointerCapture(event.pointerId);
    setDrag({ kind: "draw", page: number, startX: p.x, startY: p.y, id });
    setDraft({ id, page: number, x: p.x, y: p.y, w: 0, h: 0 });
    event.preventDefault();
  }

  function startMove(event: ReactPointerEvent, box: Drawn) {
    if (event.button !== 0) return;
    event.stopPropagation();
    onSelect(box.id);
    if (drawing) return;
    const p = point(event);
    surface.current!.setPointerCapture(event.pointerId);
    setDrag({ kind: "move", id: box.id, startX: p.x, startY: p.y, orig: box });
    event.preventDefault();
  }

  function startResize(event: ReactPointerEvent, box: Drawn, corner: "nw" | "ne" | "sw" | "se") {
    if (event.button !== 0) return;
    event.stopPropagation();
    surface.current!.setPointerCapture(event.pointerId);
    setDrag({ kind: "resize", id: box.id, corner, orig: box });
    event.preventDefault();
  }

  function move(event: ReactPointerEvent) {
    if (!drag) return;
    const p = point(event);
    if (drag.kind === "draw") {
      setDraft({
        id: drag.id,
        page: number,
        x: Math.min(drag.startX, p.x),
        y: Math.min(drag.startY, p.y),
        w: Math.abs(p.x - drag.startX),
        h: Math.abs(p.y - drag.startY),
      });
    } else if (drag.kind === "move") {
      const { orig } = drag;
      onChange({ ...orig, x: clamp(orig.x + p.x - drag.startX, 0, 1 - orig.w), y: clamp(orig.y + p.y - drag.startY, 0, 1 - orig.h) });
    } else {
      const { orig, corner } = drag;
      let x0 = orig.x, y0 = orig.y, x1 = orig.x + orig.w, y1 = orig.y + orig.h;
      if (corner.includes("w")) x0 = p.x;
      if (corner.includes("e")) x1 = p.x;
      if (corner.includes("n")) y0 = p.y;
      if (corner.includes("s")) y1 = p.y;
      onChange({ ...orig, x: Math.min(x0, x1), y: Math.min(y0, y1), w: Math.max(MIN_SIZE, Math.abs(x1 - x0)), h: Math.max(MIN_SIZE, Math.abs(y1 - y0)) });
    }
  }

  function end() {
    if (drag?.kind === "draw" && draft && draft.w > MIN_SIZE && draft.h > MIN_SIZE) {
      onAdd(draft);
      onSelect(draft.id);
    }
    setDrag(null);
    setDraft(null);
  }

  const ratio = size ? size.height / size.width : 792 / 612;
  const style = (r: Rect) => ({ left: `${r.x * 100}%`, top: `${r.y * 100}%`, width: `${r.w * 100}%`, height: `${r.h * 100}%` });

  return (
    <figure className={styles.page} ref={(node) => register(number, node)}>
      <div
        ref={surface}
        className={`${styles.surface}${drawing ? ` ${styles.drawing}` : ""}`}
        style={{ aspectRatio: `1 / ${ratio}` }}
        onPointerDown={(event) => {
          if (!drawing) onSelect(null);
          start(event);
        }}
        onPointerMove={move}
        onPointerUp={end}
        onPointerCancel={end}
      >
        {src ? <img src={src} alt={`Page ${number}`} draggable={false} /> : <span className={styles.placeholder} />}
        {matchBoxes.map((box, i) => (
          <span key={`m${i}`} className={styles.matchBox} style={style(box)} />
        ))}
        {drawn.map((box) => (
          <span
            key={box.id}
            className={`${styles.box}${selected === box.id ? ` ${styles.selected}` : ""}`}
            style={style(box)}
            onPointerDown={(event) => startMove(event, box)}
          >
            {selected === box.id && !drawing && (
              <>
                {(["nw", "ne", "sw", "se"] as const).map((corner) => (
                  <span
                    key={corner}
                    className={`${styles.handle} ${styles[corner]}`}
                    onPointerDown={(event) => startResize(event, box, corner)}
                  />
                ))}
                <button
                  type="button"
                  className={styles.remove}
                  aria-label="Delete this box"
                  onPointerDown={(event) => event.stopPropagation()}
                  onClick={() => onDelete(box.id)}
                >
                  Delete
                </button>
              </>
            )}
          </span>
        ))}
        {draft && <span className={styles.box} style={style(draft)} />}
      </div>
      <figcaption className={styles.caption}>Page {number}</figcaption>
    </figure>
  );
}

/** Find personal data or draw boxes, then save a copy with the content under the boxes deleted. */
export default function RedactTool() {
  const preview = usePdfPreview();
  const { file, total, password, setStatus } = preview;
  const sizes = usePageSizes(preview);
  const images = usePageImages(file, password, total);

  const [drawing, setDrawing] = useState(true);
  const [drawn, setDrawn] = useState<Drawn[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [findOpen, setFindOpen] = useState(false);
  const [kinds, setKinds] = useState<Set<string>>(new Set(KINDS.filter((k) => k.on).map((k) => k.kind)));
  const [terms, setTerms] = useState("");
  const [searching, setSearching] = useState(false);
  const [matches, setMatches] = useState<Match[] | null>(null);
  const [noText, setNoText] = useState<number[]>([]);
  const [fill, setFill] = useState<"black" | "white">("black");
  const [label, setLabel] = useState("");
  const [scrub, setScrub] = useState(true);
  const [rasterize, setRasterize] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [summary, setSummary] = useState<string | null>(null);
  const pageNodes = useRef(new Map<number, HTMLElement>());
  const findId = useRef(0);
  const findPanel = useRef<HTMLDivElement>(null);
  // On narrow windows the panel sits below the pages; bring it into view when it opens.
  useEffect(() => {
    if (findOpen) findPanel.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [findOpen]);

  useEffect(() => {
    setDrawn([]);
    setSelected(null);
    setMatches(null);
    setNoText([]);
    setConfirming(false);
    setSummary(null);
  }, [file]);

  const deleteBox = useCallback((id: number) => {
    setDrawn((boxes) => boxes.filter((b) => b.id !== id));
    setSelected(null);
  }, []);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      const target = event.target as HTMLElement | null;
      if (selected === null || (target && /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName))) return;
      if (event.key === "Delete" || event.key === "Backspace") {
        event.preventDefault();
        deleteBox(selected);
      } else if (event.key === "Escape") {
        setSelected(null);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selected, deleteBox]);

  const register = useCallback((page: number, node: HTMLElement | null) => {
    if (node) pageNodes.current.set(page, node);
    else pageNodes.current.delete(page);
  }, []);

  const jump = (page: number) => pageNodes.current.get(page)?.scrollIntoView({ behavior: "smooth", block: "start" });

  async function search() {
    if (!file) return;
    const termList = terms
      .split(",")
      .map((t) => t.trim())
      .filter(Boolean);
    if (!kinds.size && !termList.length) return setStatus({ kind: "error", text: "Choose what to look for, or type a few words" });
    const id = ++findId.current;
    setSearching(true);
    setStatus({ kind: "info", text: "Searching the text…" });
    const form = new FormData();
    form.append("file", file);
    form.append("action", "find");
    form.append("patterns", [...kinds].join(","));
    form.append("terms", JSON.stringify(termList));
    if (password) form.append("password", password);
    try {
      const response = await fetch("/api/pdf/redact", { method: "POST", body: form });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error ?? response.statusText);
      if (id !== findId.current) return;
      const found = data as FindResponse;
      setMatches(found.matches.map((m, i) => ({ ...m, id: i, checked: true })));
      setNoText(found.no_text_pages);
      setSummary(null);
      setStatus(null);
    } catch (error) {
      if (id === findId.current) setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      if (id === findId.current) setSearching(false);
    }
  }

  const groups = useMemo(() => {
    const byKind = new Map<string, Match[]>();
    for (const m of matches ?? []) byKind.set(m.kind, [...(byKind.get(m.kind) ?? []), m]);
    return [...byKind.entries()];
  }, [matches]);

  const matchBoxesByPage = useMemo(() => {
    const out = new Map<number, Rect[]>();
    for (const m of matches ?? []) if (m.checked) out.set(m.page, [...(out.get(m.page) ?? []), ...m.boxes]);
    return out;
  }, [matches]);

  const allBoxes = useMemo(
    () => [
      ...drawn.map(({ page, x, y, w, h }) => ({ page, x, y, w, h })),
      ...(matches ?? []).filter((m) => m.checked).flatMap((m) => m.boxes.map((b) => ({ page: m.page, ...b }))),
    ],
    [drawn, matches],
  );
  const boxPages = new Set(allBoxes.map((b) => b.page));

  function setChecked(ids: Set<number>, checked: boolean) {
    setMatches((current) => current && current.map((m) => (ids.has(m.id) ? { ...m, checked } : m)));
  }

  async function redact() {
    if (!file || !allBoxes.length) return;
    setConfirming(false);
    setBusy(true);
    setSummary(null);
    setStatus({ kind: "info", text: "Redacting and checking the result…" });
    const name = outputName(file, "redacted");
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("action", "redact");
      form.append("boxes", JSON.stringify(allBoxes));
      form.append("fill", fill);
      if (label.trim()) form.append("label", label.trim());
      form.append("scrub", scrub ? "1" : "0");
      form.append("rasterize", rasterize ? "1" : "0");
      if (password) form.append("password", password);
      const response = await fetch("/api/pdf/redact", { method: "POST", body: form });
      const header = decodeURIComponent(response.headers.get(SUMMARY_HEADER) ?? "");
      await download(response, name);
      setSummary(header || "Redacted");
      setStatus({ kind: "ok", text: `Saved ${name}` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  const checkedCount = (matches ?? []).filter((m) => m.checked).length;
  const verified = summary !== null && summary.split("; ").includes("verified");

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <>
          <div className="toolbar">
            <div className="segmented" role="group" aria-label="Mouse mode">
              <button type="button" className={drawing ? "active" : ""} onClick={() => setDrawing(true)}>
                Draw box
              </button>
              <button type="button" className={!drawing ? "active" : ""} onClick={() => setDrawing(false)}>
                Select
              </button>
            </div>
            <button type="button" className={styles.toolButton} aria-expanded={findOpen} onClick={() => setFindOpen((v) => !v)}>
              {findOpen ? "Hide find" : "Find"}
            </button>
            <span className="summary">
              {allBoxes.length
                ? `${plural(allBoxes.length, "area")} on ${plural(boxPages.size, "page")} to redact`
                : drawing
                  ? "Drag on a page to cover what should go, or use Find"
                  : "Click a box to move, resize or delete it"}
            </span>
            <button type="button" className="primary" disabled={!allBoxes.length || busy} onClick={() => setConfirming(true)}>
              {busy ? "Redacting…" : "Redact and download"}
            </button>
          </div>

          <div className={styles.layout}>
            <div className={styles.side}>
              {confirming && (
                <div className={styles.panel} role="alertdialog" aria-labelledby="redact-confirm">
                  <h3 id="redact-confirm">Permanently remove this content?</h3>
                  <p>
                    The text, images and drawings under {plural(allBoxes.length, "area")} on {plural(boxPages.size, "page")} will
                    be deleted from the saved copy, not just covered. This can&apos;t be undone in that copy. Your original
                    file is not changed.
                  </p>
                  <div className={styles.row}>
                    <button type="button" className="primary" onClick={() => void redact()}>
                      Redact and download
                    </button>
                    <button type="button" className={styles.toolButton} onClick={() => setConfirming(false)}>
                      Cancel
                    </button>
                  </div>
                </div>
              )}

              {summary !== null && (
                <div className={styles.panel}>
                  <h3>{verified ? "Done and verified" : "Done"}</h3>
                  {verified && (
                    <p>
                      The saved file was checked after writing: the redacted text can&apos;t be found in it and the pixels under
                      the boxes are the fill colour.
                    </p>
                  )}
                  <p className={styles.small}>{summary}</p>
                </div>
              )}

              {findOpen && (
                <div className={styles.panel} ref={findPanel}>
                  <h3>Find</h3>
                  <fieldset className={styles.kinds}>
                    <legend className={styles.small}>Look for</legend>
                    {KINDS.map(({ kind, label: name }) => (
                      <label key={kind} className="spec">
                        <input
                          type="checkbox"
                          checked={kinds.has(kind)}
                          onChange={(event) =>
                            setKinds((current) => {
                              const next = new Set(current);
                              if (event.target.checked) next.add(kind);
                              else next.delete(kind);
                              return next;
                            })
                          }
                        />
                        {name}
                      </label>
                    ))}
                  </fieldset>
                  <form
                    className={styles.stack}
                    onSubmit={(event) => {
                      event.preventDefault();
                      void search();
                    }}
                  >
                    <label className={styles.field}>
                      <span>Words to find, separated by commas</span>
                      <input
                        value={terms}
                        maxLength={2000}
                        placeholder="Names, account numbers…"
                        onChange={(event) => setTerms(event.target.value)}
                      />
                    </label>
                    <div className={styles.row}>
                      <button type="submit" className={styles.toolButton} disabled={searching}>
                        {searching ? "Searching…" : "Search"}
                      </button>
                    </div>
                  </form>

                  {noText.length > 0 && (
                    <div className="notice">
                      <strong>{where(noText)} {noText.length === 1 ? "has" : "have"} no text layer</strong>
                      <p>
                        They look like scans, so they couldn&apos;t be searched. Run them through{" "}
                        <Link href="/tools/ocr">Make searchable (OCR)</Link> first, or draw boxes over them by hand.
                      </p>
                    </div>
                  )}

                  {matches !== null &&
                    (matches.length === 0 ? (
                      <p className={styles.small}>Nothing found{noText.length ? " in the pages with text" : ""}.</p>
                    ) : (
                      <div className={styles.matches}>
                        <p className={styles.small}>
                          {checkedCount} of {plural(matches.length, "match")} ticked. Ticked matches show as dashed boxes and
                          are redacted with your boxes.
                        </p>
                        {groups.map(([kind, items]) => {
                          const all = items.every((m) => m.checked);
                          return (
                            <div key={kind} className={styles.group}>
                              <label className={`spec ${styles.groupHead}`}>
                                <input
                                  type="checkbox"
                                  checked={all}
                                  onChange={() => setChecked(new Set(items.map((m) => m.id)), !all)}
                                />
                                {GROUP_NAMES[kind] ?? kind} ({items.length})
                              </label>
                              <ul>
                                {items.map((m) => (
                                  <li key={m.id}>
                                    <input
                                      type="checkbox"
                                      aria-label={`Redact ${m.text}`}
                                      checked={m.checked}
                                      onChange={(event) => setChecked(new Set([m.id]), event.target.checked)}
                                    />
                                    <button type="button" className="link-button" onClick={() => jump(m.page)}>
                                      {m.text}
                                    </button>
                                    <span className={styles.small}>page {m.page}</span>
                                  </li>
                                ))}
                              </ul>
                            </div>
                          );
                        })}
                      </div>
                    ))}
                </div>
              )}

              <div className={styles.panel}>
                <h3>Options</h3>
                <div className={styles.row}>
                  <span className={styles.small}>Fill</span>
                  <div className="segmented small" role="group" aria-label="Fill colour">
                    <button type="button" className={fill === "black" ? "active" : ""} onClick={() => setFill("black")}>
                      Black
                    </button>
                    <button type="button" className={fill === "white" ? "active" : ""} onClick={() => setFill("white")}>
                      White
                    </button>
                  </div>
                </div>
                <label className={styles.field}>
                  <span>Label in each box (optional)</span>
                  <input value={label} maxLength={40} placeholder="REDACTED" onChange={(event) => setLabel(event.target.value)} />
                </label>
                <label className="spec">
                  <input type="checkbox" checked={scrub} onChange={(event) => setScrub(event.target.checked)} />
                  Also remove hidden data (metadata, attachments, scripts)
                </label>
                <label className="spec">
                  <input type="checkbox" checked={rasterize} onChange={(event) => setRasterize(event.target.checked)} />
                  Turn redacted pages into images (safest; their text can&apos;t be selected afterwards)
                </label>
              </div>
            </div>

            <div className={styles.pages}>
              {Array.from({ length: total }, (_, i) => i + 1).map((n) => (
                <PageView
                  key={n}
                  number={n}
                  size={sizes[n - 1]}
                  src={images.urls[n]}
                  onVisible={() => images.request(n)}
                  drawing={drawing}
                  drawn={drawn.filter((b) => b.page === n)}
                  matchBoxes={matchBoxesByPage.get(n) ?? []}
                  selected={selected}
                  onSelect={setSelected}
                  onChange={(box) => setDrawn((boxes) => boxes.map((b) => (b.id === box.id ? box : b)))}
                  onAdd={(box) => setDrawn((boxes) => [...boxes, box])}
                  onDelete={deleteBox}
                  register={register}
                />
              ))}
            </div>
          </div>
        </>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
