"use client";

import { useEffect, useRef, useState } from "react";
import { loadPdf, usePdfPreview } from "@/lib/usePdfPreview";
import { ThumbSource } from "@/lib/thumbs";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import LazyThumb from "@/components/LazyThumb";
import { PagesField, cleanSpec, outputName } from "./edit-shared";
import styles from "./flatten.module.css";

type Counts = { filled: number; empty: number };
type Scan = {
  pages: number;
  forms: { total: number; filled: number; empty: number; by_type: Record<string, Counts>; pages: number[]; no_appearance: number };
  annotations: {
    total: number;
    by_type: Record<string, number>;
    by_page: Record<string, Record<string, number>>;
    pages: number[];
    no_appearance: number;
    hidden: number;
    popups: number;
  };
  links: { total: number; pages: number[] };
  first_affected_page: number | null;
};

const SUMMARY_HEADER = "X-Doctools-Summary";
const DPIS = [150, 200, 300];

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** Plain names for annotation subtypes: [singular, plural]. */
const KIND_NAMES: Record<string, [string, string]> = {
  Text: ["comment", "comments"],
  FreeText: ["text box", "text boxes"],
  Highlight: ["highlight", "highlights"],
  Underline: ["underline", "underlines"],
  StrikeOut: ["strikethrough", "strikethroughs"],
  Squiggly: ["squiggly underline", "squiggly underlines"],
  Square: ["rectangle", "rectangles"],
  Circle: ["ellipse", "ellipses"],
  Line: ["line", "lines"],
  Polygon: ["polygon", "polygons"],
  PolyLine: ["connected line", "connected lines"],
  Ink: ["drawing", "drawings"],
  Stamp: ["stamp", "stamps"],
  Caret: ["insertion mark", "insertion marks"],
  FileAttachment: ["attached-file icon", "attached-file icons"],
  Sound: ["sound icon", "sound icons"],
  Redact: ["redaction mark (not applied)", "redaction marks (not applied)"],
  Watermark: ["watermark", "watermarks"],
};

const FIELD_NAMES: Record<string, [string, string]> = {
  text: ["text field", "text fields"],
  checkbox: ["check box", "check boxes"],
  radio: ["radio button group", "radio button groups"],
  choice: ["list or drop-down", "lists and drop-downs"],
  button: ["button", "buttons"],
  signature: ["signature field", "signature fields"],
};

function kindName(kind: string, n: number): string {
  const [one, many] = KIND_NAMES[kind] ?? [`${kind} annotation`, `${kind} annotations`];
  return plural(n, one, many);
}

/** "page 2" / "pages 2–3" / "pages 1, 3–4". */
function where(pages: number[]): string {
  const parts: [number, number][] = [];
  for (const n of pages) {
    const last = parts[parts.length - 1];
    if (last && last[1] === n - 1) last[1] = n;
    else parts.push([n, n]);
  }
  const text = parts.map(([a, b]) => (a === b ? `${a}` : `${a}–${b}`)).join(", ");
  return `${pages.length === 1 ? "page" : "pages"} ${text}`;
}

function formLabel(scan: Scan): string {
  const { filled, empty } = scan.forms;
  const parts = [];
  if (filled) parts.push(plural(filled, "filled form field"));
  if (empty) parts.push(filled ? `${empty} empty` : plural(empty, "empty form field"));
  return parts.join(", ");
}

function formDetails(scan: Scan): string[] {
  const lines = Object.entries(scan.forms.by_type).map(([kind, c]) => {
    const [one, many] = FIELD_NAMES[kind] ?? [kind, kind];
    const n = c.filled + c.empty;
    const state = kind === "button" ? "" : ` (${c.filled} filled)`;
    return `${plural(n, one, many)}${state}`;
  });
  lines.push(`On ${where(scan.forms.pages)}`);
  if (scan.forms.no_appearance) {
    lines.push(`${plural(scan.forms.no_appearance, "field has", "fields have")} no drawn appearance yet; one is made for it`);
  }
  return lines;
}

function annotationLabel(scan: Scan): string {
  const entries = Object.entries(scan.annotations.by_type).sort((a, b) => b[1] - a[1]);
  const shown = entries.slice(0, 3).map(([kind, n]) => kindName(kind, n));
  const rest = entries.slice(3).reduce((sum, [, n]) => sum + n, 0);
  if (rest) shown.push(plural(rest, "other mark"));
  return `${shown.join(", ")} on ${where(scan.annotations.pages)}`;
}

function annotationDetails(scan: Scan): string[] {
  const lines = Object.entries(scan.annotations.by_page).map(
    ([page, kinds]) => `Page ${page}: ${Object.entries(kinds).map(([kind, n]) => kindName(kind, n)).join(", ")}`,
  );
  if (scan.annotations.popups) lines.push("Pop-up notes are removed with their comments");
  if (scan.annotations.hidden) lines.push(`${plural(scan.annotations.hidden, "hidden mark is", "hidden marks are")} removed without being drawn`);
  if (scan.annotations.no_appearance) {
    lines.push(
      `${plural(scan.annotations.no_appearance, "mark has", "marks have")} nothing drawn to bake in and ${scan.annotations.no_appearance === 1 ? "stays" : "stay"} as ${scan.annotations.no_appearance === 1 ? "it is" : "they are"}`,
    );
  }
  return lines;
}

/** Page n at a fixed width, before or after. */
function Figure({ src, onVisible, caption }: { src?: string; onVisible: () => void; caption: string }) {
  return (
    <figure className={styles.figure}>
      <div className={styles.frame}>
        <LazyThumb src={src} onVisible={onVisible} />
      </div>
      <figcaption className={styles.caption}>{caption}</figcaption>
    </figure>
  );
}

/** Bake form fields and comments into the page so they can no longer be changed. */
export default function FlattenTool() {
  const preview = usePdfPreview(() => setPages(""));
  const { file, total, password, setStatus } = preview;
  const [scan, setScan] = useState<Scan | null>(null);
  const [forms, setForms] = useState(true);
  const [annotations, setAnnotations] = useState(true);
  const [keepLinks, setKeepLinks] = useState(true);
  const [rasterize, setRasterize] = useState(false);
  const [dpi, setDpi] = useState(200);
  const [pages, setPages] = useState("");
  const [busy, setBusy] = useState(false);
  const [summary, setSummary] = useState<string | null>(null);
  const [after, setAfter] = useState<string | undefined>(undefined);
  const result = useRef<ThumbSource | null>(null);

  function clearResult() {
    result.current?.close();
    result.current = null;
    setAfter(undefined);
    setSummary(null);
  }

  useEffect(() => () => result.current?.close(), []);

  useEffect(() => {
    setScan(null);
    clearResult();
    if (!file || !total) return;
    let cancelled = false;
    const form = new FormData();
    form.append("file", file);
    form.append("action", "scan");
    if (password) form.append("password", password);
    setStatus({ kind: "info", text: "Looking for form fields and comments…" });
    fetch("/api/pdf/flatten", { method: "POST", body: form })
      .then(async (response) => {
        const data = await response.json();
        if (!response.ok) throw new Error(data.error ?? response.statusText);
        return data as Scan;
      })
      .then((data) => {
        if (cancelled) return;
        setScan(data);
        setForms(data.forms.total > 0);
        setAnnotations(data.annotations.total > 0);
        setKeepLinks(true);
        setRasterize(false);
        setStatus(null);
      })
      .catch((error: Error) => !cancelled && setStatus({ kind: "error", text: error.message }));
    return () => {
      cancelled = true;
    };
  }, [file, total]);

  const hasForms = !!scan && scan.forms.total > 0;
  const hasNotes = !!scan && scan.annotations.total > 0;
  const hasLinks = !!scan && scan.links.total > 0;
  const nothing = !!scan && !hasForms && !hasNotes;
  const canRun = !!scan && (rasterize || (forms && hasForms) || (annotations && hasNotes));
  const page = Math.min(Math.max(scan?.first_affected_page ?? 1, 1), total || 1);

  async function run() {
    if (!file || !scan) return;
    const spec = cleanSpec(pages, total);
    if (spec === null) return setStatus({ kind: "error", text: "Those pages aren't in this PDF" });
    setBusy(true);
    clearResult();
    setStatus({ kind: "info", text: rasterize ? "Turning pages into images…" : "Flattening…" });
    const name = outputName(file, "flattened");
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("action", "flatten");
      form.append("forms", String(forms && hasForms));
      form.append("annotations", String(annotations && hasNotes));
      form.append("keepLinks", String(keepLinks));
      form.append("rasterize", String(rasterize));
      form.append("dpi", String(dpi));
      form.append("pages", spec);
      if (password) form.append("password", password);
      const response = await fetch("/api/pdf/flatten", { method: "POST", body: form });
      if (!response.ok) {
        const { error } = await response.json().catch(() => ({ error: response.statusText }));
        throw new Error(error);
      }
      const header = decodeURIComponent(response.headers.get(SUMMARY_HEADER) ?? "");
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      Object.assign(document.createElement("a"), { href: url, download: name }).click();
      URL.revokeObjectURL(url);
      setSummary(header ? header.charAt(0).toUpperCase() + header.slice(1) + "." : "Flattened.");
      setStatus({ kind: "ok", text: `Saved ${name}` });
      // The result is written without a password.
      const doc = await loadPdf(await blob.arrayBuffer());
      result.current = new ThumbSource(doc, (n, thumb) => n === page && setAfter(thumb));
      result.current.request(page);
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <div className={styles.layout}>
          <div className={styles.controls}>
            {scan && (
              <div className={styles.panel}>
                <h3>{nothing ? "No form fields or comments found" : "Found in this PDF"}</h3>
                {nothing && (
                  <p>
                    There is nothing here to flatten.{hasLinks ? ` The ${plural(scan.links.total, "link")} can stay as they are.` : ""} You can
                    still turn the pages into images below, which stops the text from being edited or copied.
                  </p>
                )}
                <ul className={styles.items}>
                  {hasForms && (
                    <li>
                      <label>
                        <input type="checkbox" checked={forms} onChange={(e) => setForms(e.target.checked)} />
                        {formLabel(scan)}
                      </label>
                      <ul className={styles.details}>
                        {formDetails(scan).map((line) => (
                          <li key={line}>{line}</li>
                        ))}
                      </ul>
                    </li>
                  )}
                  {hasNotes && (
                    <li>
                      <label>
                        <input type="checkbox" checked={annotations} onChange={(e) => setAnnotations(e.target.checked)} />
                        {annotationLabel(scan)}
                      </label>
                      <ul className={styles.details}>
                        {annotationDetails(scan).map((line) => (
                          <li key={line}>{line}</li>
                        ))}
                      </ul>
                    </li>
                  )}
                  {hasLinks && (
                    <li>
                      <label>
                        <input type="checkbox" checked={keepLinks} onChange={(e) => setKeepLinks(e.target.checked)} />
                        Keep {plural(scan.links.total, "link")} clickable
                      </label>
                      <ul className={styles.details}>
                        <li>
                          On {where(scan.links.pages)}. Untick to remove {scan.links.total === 1 ? "it" : "them"}.
                        </li>
                      </ul>
                    </li>
                  )}
                  <li>
                    <label>
                      <input type="checkbox" checked={rasterize} onChange={(e) => setRasterize(e.target.checked)} />
                      Also turn pages into images (strongest, text no longer selectable)
                    </label>
                    <ul className={styles.details}>
                      <li>
                        Each page becomes a picture of itself, so nothing on it can be edited or picked apart. Text can no longer be
                        selected or searched; run OCR afterwards if you need that. Files get larger.
                      </li>
                    </ul>
                    {rasterize && (
                      <label className={`spec ${styles.dpi}`}>
                        Resolution
                        <select value={dpi} onChange={(e) => setDpi(Number(e.target.value))}>
                          {DPIS.map((value) => (
                            <option key={value} value={value}>
                              {value} dpi{value === 200 ? " (recommended)" : ""}
                            </option>
                          ))}
                        </select>
                      </label>
                    )}
                  </li>
                </ul>

                <div className={styles.row}>
                  <PagesField value={pages} onChange={setPages} total={total} />
                  <button className="primary" disabled={busy || !canRun} onClick={() => void run()}>
                    {busy ? "Flattening…" : "Flatten"}
                  </button>
                </div>
              </div>
            )}

            {summary && (
              <div className={styles.panel}>
                <h3>Done</h3>
                <p>{summary}</p>
              </div>
            )}
          </div>

          <div className={styles.compare}>
            <Figure src={preview.thumbs[page]} onVisible={() => preview.requestThumb(page)} caption={`Page ${page} before`} />
            {summary && <Figure src={after} onVisible={() => result.current?.request(page)} caption={`Page ${page} after`} />}
          </div>
        </div>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
