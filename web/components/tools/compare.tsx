"use client";

import { Fragment, useEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import type { PDFDocumentProxy, PDFPageProxy } from "pdfjs-dist";
import { download, loadPdf, type Status } from "@/lib/usePdfPreview";
import styles from "./compare.module.css";

// ---- result shape (doctools pdf compare --json) ----------------------------------------------

type Box = [number, number, number, number]; // x0, top, x1, bottom as fractions of the page
type Run = { text: string; box: Box; boxes: Box[] };
type Segment = { op: "equal" | "delete" | "insert"; text: string };
type TextDiff = {
  inserted: Run[];
  deleted: Run[];
  segments: Segment[];
  words: number;
  changes: { type: "changed" | "added" | "removed"; old: string; new: string }[];
};
type Visual = { percent: number; boxes: Box[]; other: number };
type Pair = { old: number; new: number; similarity: number; changed: boolean; text: TextDiff | null; visual: Visual | null };
type Result = {
  old: { name: string; pages: number };
  new: { name: string; pages: number };
  identical: boolean;
  summary: { pages_old: number; pages_new: number; changed: number; added: number; removed: number; unchanged: number };
  pairs: Pair[];
  added: number[];
  removed: number[];
  sequence: ({ kind: "pair"; old: number; new: number } | { kind: "added"; new: number } | { kind: "removed"; old: number })[];
};

type Change = { kind: "pair"; pair: Pair } | { kind: "added"; page: number } | { kind: "removed"; page: number };
type View = "text" | "visual";

const ZOOMS = [
  { label: "Fit", value: 1 },
  { label: "150%", value: 1.5 },
  { label: "200%", value: 2 },
];

function plural(n: number, word: string) {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

function changeLabel(change: Change): string {
  if (change.kind === "added") return `Page ${change.page} added`;
  if (change.kind === "removed") return `Page ${change.page} removed`;
  return `Page ${change.pair.old} → ${change.pair.new}`;
}

function changeDetail(change: Change): string {
  if (change.kind === "added") return "Only in the changed file";
  if (change.kind === "removed") return "Only in the original file";
  const { text, visual } = change.pair;
  if (text && text.words) {
    const kinds = new Set(text.changes.map((c) => c.type));
    const verb = kinds.size === 1 && kinds.has("added") ? "added" : kinds.size === 1 && kinds.has("removed") ? "removed" : "changed";
    return `${plural(text.words, "word")} ${verb}${visual?.other ? `, ${plural(visual.other, "other visual change")}` : ""}`;
  }
  if (visual && visual.boxes.length) return `Visual change in ${plural(visual.boxes.length, "area")}`;
  return "Changed";
}

// ---- one side (original or changed) ------------------------------------------------------------

type SideState = { file: File | null; doc: PDFDocumentProxy | null; total: number; password: string; needsPassword: boolean; error: string };
const EMPTY: SideState = { file: null, doc: null, total: 0, password: "", needsPassword: false, error: "" };

/** A PDF opened in the browser (page count, password prompt, and the document for drawing pages). */
function useSide() {
  const [state, setState] = useState<SideState>(EMPTY);
  const loadId = useRef(0);
  const docRef = useRef<PDFDocumentProxy | null>(null);

  useEffect(() => () => void docRef.current?.loadingTask.destroy(), []);

  async function open(file: File, password = "") {
    const id = ++loadId.current;
    void docRef.current?.loadingTask.destroy();
    docRef.current = null;
    setState({ ...EMPTY, file, password });
    try {
      const doc = await loadPdf(await file.arrayBuffer(), password || undefined);
      if (id !== loadId.current) return void doc.loadingTask.destroy();
      docRef.current = doc;
      setState({ file, doc, total: doc.numPages, password, needsPassword: false, error: "" });
    } catch (error) {
      if (id !== loadId.current) return;
      if ((error as Error).name === "PasswordException") {
        setState({ ...EMPTY, file, password, needsPassword: true, error: password ? "Wrong password" : "" });
      } else {
        setState({ ...EMPTY, file, error: `Could not read this PDF: ${(error as Error).message}` });
      }
    }
  }

  return { ...state, open, setPassword: (password: string) => setState((s) => ({ ...s, password })) };
}

type Side = ReturnType<typeof useSide>;

function Slot({ label, side, onFiles }: { label: string; side: Side; onFiles: (files: File[]) => void }) {
  const [dragging, setDragging] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const id = `password-${label.toLowerCase()}`;

  return (
    <div className={styles.slot}>
      <span className={styles.slotLabel}>{label}</span>
      <div
        className={`dropzone${dragging ? " dragging" : ""} ${styles.drop}`}
        role="button"
        tabIndex={0}
        aria-label={`Choose the ${label.toLowerCase()} PDF`}
        onClick={() => input.current?.click()}
        onKeyDown={(event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            input.current?.click();
          }
        }}
        onDragOver={(event) => {
          if (!event.dataTransfer.types.includes("Files")) return;
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault();
          setDragging(false);
          onFiles(Array.from(event.dataTransfer.files));
        }}
      >
        <input
          ref={input}
          type="file"
          accept="application/pdf,.pdf"
          hidden
          onChange={(event) => {
            onFiles(Array.from(event.target.files ?? []));
            event.target.value = "";
          }}
        />
        {side.file ? (
          <span>
            <strong>{side.file.name}</strong>
            {side.total > 0 && <> · {plural(side.total, "page")}</>} · <u>choose another</u>
          </span>
        ) : (
          <span>
            <strong>Drop the {label.toLowerCase()} PDF here</strong> or click to choose it
          </span>
        )}
      </div>
      {side.needsPassword && side.file && (
        <form
          className="password"
          onSubmit={(event) => {
            event.preventDefault();
            void side.open(side.file!, side.password);
          }}
        >
          <label htmlFor={id}>Password</label>
          <input id={id} type="password" value={side.password} onChange={(e) => side.setPassword(e.target.value)} autoFocus />
          <button type="submit">Open</button>
        </form>
      )}
      {side.error && (
        <p className="status error" role="alert">
          {side.error}
        </p>
      )}
    </div>
  );
}

// ---- page with highlights ------------------------------------------------------------------------

type Mark = { box: Box; kind: "del" | "ins" | "visual-old" | "visual-new" };

/** One page drawn at the pane width (times zoom) with highlight boxes on top. */
function PageView({
  doc,
  page,
  width,
  zoom,
  marks,
  whole,
  pane,
  focus,
}: {
  doc: PDFDocumentProxy;
  page: number;
  width: number;
  zoom: number;
  marks: Mark[];
  whole?: "added" | "removed";
  pane: RefObject<HTMLDivElement | null>;
  focus: number | null;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [size, setSize] = useState<{ w: number; h: number } | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!width) return;
    let cancelled = false;
    let task: ReturnType<PDFPageProxy["render"]> | null = null;
    setFailed(false);
    void (async () => {
      try {
        const pdfPage = await doc.getPage(page);
        if (cancelled || !canvas.current) return;
        const base = pdfPage.getViewport({ scale: 1 });
        const cssWidth = Math.floor(width * zoom);
        const cssHeight = Math.round((cssWidth * base.height) / base.width);
        const ratio = window.devicePixelRatio || 1;
        const viewport = pdfPage.getViewport({ scale: (cssWidth / base.width) * ratio });
        canvas.current.width = Math.ceil(viewport.width);
        canvas.current.height = Math.ceil(viewport.height);
        setSize({ w: cssWidth, h: cssHeight });
        task = pdfPage.render({ canvas: canvas.current, viewport });
        await task.promise;
      } catch (error) {
        if (!cancelled && (error as Error).name !== "RenderingCancelledException") setFailed(true);
      }
    })();
    return () => {
      cancelled = true;
      task?.cancel();
    };
  }, [doc, page, width, zoom]);

  // Bring the first change into view when the page (or the change) is shown.
  useEffect(() => {
    if (!size || !pane.current) return;
    pane.current.scrollTop = focus === null ? 0 : Math.max(0, focus * size.h - 60);
    // Only when a different page or change is shown, not on every zoom.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [size?.h, page, focus]);

  return (
    <div className={styles.sheet} style={size ? { width: size.w, height: size.h } : { width: Math.floor(width * zoom), minHeight: 200 }}>
      <canvas ref={canvas} className={styles.canvas} style={size ? { width: size.w, height: size.h } : undefined} aria-label={`Page ${page}`} />
      {failed && <p className={styles.placeholder}>Could not draw this page</p>}
      {size &&
        marks.map((mark, index) => (
          <span
            key={index}
            className={`${styles.mark} ${styles[mark.kind]}`}
            style={{
              left: `${mark.box[0] * 100}%`,
              top: `${mark.box[1] * 100}%`,
              width: `${(mark.box[2] - mark.box[0]) * 100}%`,
              height: `${(mark.box[3] - mark.box[1]) * 100}%`,
            }}
          />
        ))}
      {whole && <span className={`${styles.whole} ${styles[whole]}`} />}
    </div>
  );
}

function Pane({
  title,
  paneRef,
  onScroll,
  children,
}: {
  title: string;
  paneRef: RefObject<HTMLDivElement | null>;
  onScroll: () => void;
  children: (width: number) => ReactNode;
}) {
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const element = paneRef.current;
    if (!element) return;
    const observer = new ResizeObserver(() => setWidth(Math.max(120, element.clientWidth - 24)));
    observer.observe(element);
    return () => observer.disconnect();
  }, [paneRef]);
  return (
    <div className={styles.paneWrap}>
      <div className={styles.paneTitle}>{title}</div>
      <div ref={paneRef} className={styles.pane} onScroll={onScroll}>
        {width > 0 && children(width)}
      </div>
    </div>
  );
}

// ---- screen ----------------------------------------------------------------------------------------

/** Compare two versions of a PDF: changed words, added or removed pages, and visual changes. */
export default function CompareTool() {
  const a = useSide();
  const b = useSide();
  const [swapped, setSwapped] = useState(false);
  const original = swapped ? b : a;
  const changed = swapped ? a : b;

  const [result, setResult] = useState<Result | null>(null);
  const [selected, setSelected] = useState(0);
  const [view, setView] = useState<View>("text");
  const [zoom, setZoom] = useState(1);
  const [busy, setBusy] = useState<"" | "compare" | "report">("");
  const [status, setStatus] = useState<Status>(null);
  const run = useRef(0);

  const left = useRef<HTMLDivElement>(null);
  const right = useRef<HTMLDivElement>(null);
  const syncing = useRef<HTMLDivElement | null>(null);
  const listRef = useRef<HTMLOListElement>(null);

  const changes: Change[] = useMemo(() => {
    if (!result) return [];
    const pairs = new Map(result.pairs.map((p) => [`${p.old}:${p.new}`, p]));
    const list: Change[] = [];
    for (const item of result.sequence) {
      if (item.kind === "added") list.push({ kind: "added", page: item.new });
      else if (item.kind === "removed") list.push({ kind: "removed", page: item.old });
      else {
        const pair = pairs.get(`${item.old}:${item.new}`);
        if (pair?.changed) list.push({ kind: "pair", pair });
      }
    }
    return list;
  }, [result]);

  const current = changes[selected] as Change | undefined;

  function reset() {
    run.current++;
    setResult(null);
    setSelected(0);
    setStatus(null);
  }

  function place(side: Side, other: Side, files: File[]) {
    const pdfs = files.filter((f) => f.name.toLowerCase().endsWith(".pdf"));
    if (!pdfs.length) {
      if (files.length) setStatus({ kind: "error", text: `${files[0].name} is not a PDF` });
      return;
    }
    reset();
    // Two files dropped at once: the first is this side, the second the other side.
    void side.open(pdfs[0]);
    if (pdfs[1]) void other.open(pdfs[1]);
  }

  function form(action: "compare" | "report") {
    const data = new FormData();
    data.append("old", original.file!);
    data.append("new", changed.file!);
    if (original.password) data.append("passwordOld", original.password);
    if (changed.password) data.append("passwordNew", changed.password);
    data.append("mode", "both");
    data.append("action", action);
    return data;
  }

  const ready = original.total > 0 && changed.total > 0;

  async function compare() {
    if (!ready) return;
    const id = ++run.current;
    setBusy("compare");
    setStatus({ kind: "info", text: "Comparing… long documents can take a minute." });
    try {
      const response = await fetch("/api/pdf/compare", { method: "POST", body: form("compare") });
      const data = await response.json();
      if (id !== run.current) return;
      if (!response.ok) throw new Error(data.error ?? response.statusText);
      setResult(data);
      setSelected(0);
      setStatus(null);
    } catch (error) {
      if (id === run.current) setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy("");
    }
  }

  async function report() {
    if (!ready || !changed.file) return;
    setBusy("report");
    setStatus({ kind: "info", text: "Making the report…" });
    try {
      const name = `${changed.file.name.replace(/\.pdf$/i, "")}-compared.pdf`;
      await download(await fetch("/api/pdf/compare", { method: "POST", body: form("report") }), name);
      setStatus({ kind: "ok", text: `Saved ${name}` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy("");
    }
  }

  function go(delta: number) {
    if (!changes.length) return;
    setSelected((index) => Math.min(changes.length - 1, Math.max(0, index + delta)));
  }

  // j / k move between changes (not while typing in a field).
  useEffect(() => {
    if (!changes.length) return;
    function onKey(event: KeyboardEvent) {
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      const target = event.target as HTMLElement | null;
      if (target && (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName))) return;
      if (event.key === "j") go(1);
      else if (event.key === "k") go(-1);
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [changes.length]);

  // Keep the selected change visible in the list.
  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>(`[data-index="${selected}"]`)?.scrollIntoView({ block: "nearest" });
  }, [selected]);

  // Default to the kind of change this page has.
  useEffect(() => {
    if (current?.kind !== "pair") return;
    const hasText = !!current.pair.text?.words;
    const hasVisual = !!current.pair.visual?.boxes.length;
    if (view === "text" && !hasText && hasVisual) setView("visual");
    // Only when another change is selected.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected, result]);

  function sync(from: RefObject<HTMLDivElement | null>, to: RefObject<HTMLDivElement | null>) {
    const source = from.current;
    const target = to.current;
    if (!source || !target) return;
    if (syncing.current && syncing.current !== source) return; // this scroll came from the other pane
    syncing.current = source;
    const y = source.scrollTop / Math.max(1, source.scrollHeight - source.clientHeight);
    const x = source.scrollLeft / Math.max(1, source.scrollWidth - source.clientWidth);
    target.scrollTop = y * (target.scrollHeight - target.clientHeight);
    target.scrollLeft = x * (target.scrollWidth - target.clientWidth);
    requestAnimationFrame(() => {
      if (syncing.current === source) syncing.current = null;
    });
  }

  // Highlights for the selected pair.
  let oldMarks: Mark[] = [];
  let newMarks: Mark[] = [];
  let focus: number | null = null;
  let note = "";
  if (current?.kind === "pair") {
    const { text, visual } = current.pair;
    if (view === "text") {
      oldMarks = (text?.deleted ?? []).flatMap((run) => run.boxes.map((box) => ({ box, kind: "del" as const })));
      newMarks = (text?.inserted ?? []).flatMap((run) => run.boxes.map((box) => ({ box, kind: "ins" as const })));
      if (!text) note = "Text was not compared.";
      else if (!text.words) note = "No text changes on this page.";
    } else {
      oldMarks = (visual?.boxes ?? []).map((box) => ({ box, kind: "visual-old" as const }));
      newMarks = (visual?.boxes ?? []).map((box) => ({ box, kind: "visual-new" as const }));
      if (!visual) note = "Pixels were not compared.";
      else if (!visual.boxes.length) note = "No visual changes on this page.";
    }
    const tops = [...oldMarks, ...newMarks].map((m) => m.box[1]);
    focus = tops.length ? Math.min(...tops) : null;
  }

  const s = result?.summary;

  return (
    <section className="picker">
      <div className={styles.slots}>
        <Slot label="Original" side={original} onFiles={(files) => place(original, changed, files)} />
        <button
          type="button"
          className={styles.swap}
          onClick={() => {
            reset();
            setSwapped((value) => !value);
          }}
          disabled={!original.file && !changed.file}
          title="Swap original and changed"
        >
          Swap
        </button>
        <Slot label="Changed" side={changed} onFiles={(files) => place(changed, original, files)} />
      </div>

      <div className="toolbar">
        {s ? (
          <span className="summary">
            {result!.identical
              ? "No differences found"
              : `${plural(s.changed, "page")} changed · ${s.added} added · ${s.removed} removed · ${s.unchanged} unchanged`}
          </span>
        ) : (
          <span className="summary">{ready ? "Ready to compare" : "Choose the original and the changed PDF"}</span>
        )}
        {result && !result.identical && (
          <button type="button" className="link-button" disabled={!!busy} onClick={report}>
            {busy === "report" ? "Making report…" : "Download report (PDF)"}
          </button>
        )}
        <button type="button" className="primary" disabled={!ready || !!busy} onClick={compare}>
          {busy === "compare" ? "Comparing…" : result ? "Compare again" : "Compare"}
        </button>
      </div>

      {status && (
        <p className={`status ${status.kind}`} role={status.kind === "error" ? "alert" : "status"}>
          {status.text}
        </p>
      )}

      {result && result.identical && (
        <div className="notice">
          <p>
            No differences found between {result.old.name} and {result.new.name}.
          </p>
        </div>
      )}

      {result && current && original.doc && changed.doc && (
        <div className={styles.results}>
          <nav className={styles.changes} aria-label="Changes">
            <ol ref={listRef}>
              {changes.map((change, index) => (
                <li key={index}>
                  <button
                    type="button"
                    data-index={index}
                    className={index === selected ? styles.current : undefined}
                    aria-current={index === selected ? "true" : undefined}
                    onClick={() => setSelected(index)}
                  >
                    <span className={styles.changeName}>{changeLabel(change)}</span>
                    <span className={styles.changeDetail}>{changeDetail(change)}</span>
                  </button>
                </li>
              ))}
            </ol>
          </nav>

          <div className={styles.viewer}>
            <div className={styles.viewerBar}>
              <button type="button" className={styles.step} disabled={selected === 0} onClick={() => go(-1)} title="Previous change (k)">
                Previous change
              </button>
              <button
                type="button"
                className={styles.step}
                disabled={selected >= changes.length - 1}
                onClick={() => go(1)}
                title="Next change (j)"
              >
                Next change
              </button>
              <span className={styles.position}>
                {selected + 1} of {changes.length} · {changeLabel(current)}
              </span>
              {current.kind === "pair" && (
                <div className="segmented small" role="group" aria-label="Highlight">
                  <button type="button" className={view === "text" ? "active" : ""} aria-pressed={view === "text"} onClick={() => setView("text")}>
                    Text changes
                  </button>
                  <button type="button" className={view === "visual" ? "active" : ""} aria-pressed={view === "visual"} onClick={() => setView("visual")}>
                    Visual changes
                  </button>
                </div>
              )}
              <div className="segmented small" role="group" aria-label="Zoom">
                {ZOOMS.map((z) => (
                  <button key={z.value} type="button" className={zoom === z.value ? "active" : ""} aria-pressed={zoom === z.value} onClick={() => setZoom(z.value)}>
                    {z.label}
                  </button>
                ))}
              </div>
            </div>

            {note && <p className={styles.note}>{note}</p>}

            <div className={styles.panes}>
              <Pane
                title={current.kind === "added" ? "Original" : `Original, page ${current.kind === "pair" ? current.pair.old : current.page}`}
                paneRef={left}
                onScroll={() => sync(left, right)}
              >
                {(width) =>
                  current.kind === "added" ? (
                    <p className={styles.empty}>Not in the original</p>
                  ) : (
                    <PageView
                      doc={original.doc!}
                      page={current.kind === "pair" ? current.pair.old : current.page}
                      width={width}
                      zoom={zoom}
                      marks={oldMarks}
                      whole={current.kind === "removed" ? "removed" : undefined}
                      pane={left}
                      focus={focus}
                    />
                  )
                }
              </Pane>
              <Pane
                title={current.kind === "removed" ? "Changed" : `Changed, page ${current.kind === "pair" ? current.pair.new : current.page}`}
                paneRef={right}
                onScroll={() => sync(right, left)}
              >
                {(width) =>
                  current.kind === "removed" ? (
                    <p className={styles.empty}>Not in the changed file</p>
                  ) : (
                    <PageView
                      doc={changed.doc!}
                      page={current.kind === "pair" ? current.pair.new : current.page}
                      width={width}
                      zoom={zoom}
                      marks={newMarks}
                      whole={current.kind === "added" ? "added" : undefined}
                      pane={right}
                      focus={focus}
                    />
                  )
                }
              </Pane>
            </div>

            <p className={styles.legend}>
              <span className={`${styles.key} ${styles.del}`} /> Removed (struck through) <span className={`${styles.key} ${styles.ins}`} /> Added
              (underlined) · keys j and k move between changes
            </p>

            {current.kind === "pair" && current.pair.text && current.pair.text.segments.length > 0 && (
              <div className={styles.diff} aria-label="Text changes on this page">
                {current.pair.text.segments.map((segment, index) => (
                  <Fragment key={index}>
                    {segment.op === "delete" ? (
                      <del title="Removed">{segment.text}</del>
                    ) : segment.op === "insert" ? (
                      <ins title="Added">{segment.text}</ins>
                    ) : (
                      <span>{segment.text}</span>
                    )}{" "}
                  </Fragment>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
