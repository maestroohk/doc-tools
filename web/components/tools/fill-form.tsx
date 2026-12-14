"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import type { PDFDocumentProxy } from "pdfjs-dist";
import { download, loadPdf, usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import styles from "./fill-form.module.css";

type Kind = "text" | "multiline" | "checkbox" | "radio" | "dropdown" | "listbox" | "signature" | "button";
type Value = string | boolean | string[] | null;
type Option = { value: string; label: string };
type Widget = { page: number | null; rect: [number, number, number, number] | null };
type FormField = {
  name: string;
  kind: Kind;
  type: string;
  label: string | null;
  value: Value;
  options: Option[];
  required: boolean;
  read_only: boolean;
  max_length: number | null;
  editable: boolean;
  multi_select: boolean;
  pages: number[];
  widgets: Widget[];
};
type FormInfo = { fields: FormField[]; xfa: "none" | "hybrid" | "only"; note: string | null };
type MatchReport = {
  rows: number;
  columns: string[];
  matched: { column: string; field: string }[];
  unmatched_columns: string[];
  uncovered_fields: string[];
  problems: string[];
};
type Mode = "once" | "many";

const SUMMARY_HEADER = "X-Doctools-Summary";
const FILLABLE = new Set<Kind>(["text", "multiline", "checkbox", "radio", "dropdown", "listbox"]);
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
const stripPdf = (name: string) => name.replace(/\.pdf$/i, "");

/** "topmostSubform[0].Page1[0].first_name[0]" -> "First name". */
function humanise(name: string): string {
  const last = name.replace(/\[\d+\]/g, "").split(".").filter(Boolean).pop() ?? name;
  const words = last
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .replace(/[_\-.]+/g, " ")
    .trim()
    .toLowerCase();
  return words ? words[0].toUpperCase() + words.slice(1) : name;
}

const labelOf = (field: FormField) => field.label || humanise(field.name);
const inputId = (name: string) => `field-${name.replace(/[^\w-]/g, "_")}`;
const same = (a: Value, b: Value) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

function csvCell(value: string): string {
  return /[",\r\n;]/.test(value) ? `"${value.replace(/"/g, '""')}"` : value;
}

async function postJson<T>(form: FormData): Promise<T> {
  const response = await fetch("/api/pdf/fill-form", { method: "POST", body: form });
  const data = await response.json().catch(() => ({ error: response.statusText }));
  if (!response.ok) throw new Error(data.error ?? response.statusText);
  return data as T;
}

/** The current page of the PDF with every field's rectangle outlined; click a rectangle to pick its field. */
function PagePreview({
  doc,
  page,
  fields,
  active,
  onPick,
}: {
  doc: PDFDocumentProxy | null;
  page: number;
  fields: FormField[];
  active: string | null;
  onPick: (name: string) => void;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [ratio, setRatio] = useState(1.294);

  useEffect(() => {
    if (!doc || page < 1 || page > doc.numPages) return;
    let cancelled = false;
    let task: { cancel: () => void; promise: Promise<unknown> } | null = null;
    void (async () => {
      const pdfPage = await doc.getPage(page);
      if (cancelled) return;
      const base = pdfPage.getViewport({ scale: 1 });
      setRatio(base.height / base.width);
      const width = 640 * Math.min(2, window.devicePixelRatio || 1);
      const viewport = pdfPage.getViewport({ scale: width / base.width });
      const canvas = canvasRef.current;
      if (!canvas) return;
      canvas.width = Math.ceil(viewport.width);
      canvas.height = Math.ceil(viewport.height);
      task = pdfPage.render({ canvas, viewport });
      await task.promise.catch(() => undefined);
    })();
    return () => {
      cancelled = true;
      task?.cancel();
    };
  }, [doc, page]);

  const boxes = fields.flatMap((field) =>
    field.widgets
      .filter((w) => w.page === page && w.rect)
      .map((w, i) => ({ field, rect: w.rect as [number, number, number, number], key: `${field.name}-${i}` })),
  );

  return (
    <div className={styles.page} style={{ aspectRatio: `1 / ${ratio}` }}>
      <canvas ref={canvasRef} />
      {boxes.map(({ field, rect, key }) => (
        <button
          key={key}
          type="button"
          tabIndex={-1}
          title={labelOf(field)}
          aria-label={`Go to ${labelOf(field)}`}
          className={`${styles.box}${active === field.name ? ` ${styles.activeBox}` : ""}`}
          style={{
            left: `${rect[0] * 100}%`,
            top: `${rect[1] * 100}%`,
            width: `${rect[2] * 100}%`,
            height: `${rect[3] * 100}%`,
          }}
          onClick={() => onPick(field.name)}
        />
      ))}
    </div>
  );
}

/** One form control, chosen by field type. */
function FieldInput({
  field,
  value,
  onChange,
  onFocus,
}: {
  field: FormField;
  value: Value;
  onChange: (value: Value) => void;
  onFocus: () => void;
}) {
  const id = inputId(field.name);
  const disabled = field.read_only;
  const common = { id, disabled, onFocus };

  switch (field.kind) {
    case "multiline":
      return (
        <textarea
          {...common}
          rows={3}
          value={String(value ?? "")}
          maxLength={field.max_length ?? undefined}
          onChange={(e) => onChange(e.target.value)}
        />
      );
    case "checkbox":
      return (
        <input {...common} type="checkbox" checked={value === true} onChange={(e) => onChange(e.target.checked)} />
      );
    case "radio":
      return (
        <div className={styles.radios} role="radiogroup" aria-labelledby={`${id}-label`}>
          {field.options.map((option, i) => (
            <label key={option.value}>
              <input
                id={i === 0 ? id : undefined}
                type="radio"
                name={id}
                disabled={disabled}
                checked={value === option.value}
                onFocus={onFocus}
                onChange={() => onChange(option.value)}
              />
              {option.label}
            </label>
          ))}
          {!field.required && value !== null && !disabled && (
            <button type="button" className="link-button" onClick={() => onChange(null)}>
              Clear
            </button>
          )}
        </div>
      );
    case "dropdown":
      if (field.editable) {
        return (
          <>
            <input {...common} list={`${id}-options`} value={String(value ?? "")} onChange={(e) => onChange(e.target.value)} />
            <datalist id={`${id}-options`}>
              {field.options.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </datalist>
          </>
        );
      }
      return (
        <select {...common} value={String(value ?? "")} onChange={(e) => onChange(e.target.value)}>
          <option value="">{field.required ? "Choose…" : "(none)"}</option>
          {field.options.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      );
    case "listbox":
      if (field.multi_select) {
        const chosen = Array.isArray(value) ? value : [];
        return (
          <select
            {...common}
            multiple
            size={Math.min(6, Math.max(2, field.options.length))}
            value={chosen}
            onChange={(e) => onChange(Array.from(e.target.selectedOptions, (o) => o.value))}
          >
            {field.options.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        );
      }
      return (
        <select
          {...common}
          size={Math.min(6, Math.max(2, field.options.length + 1))}
          value={String(value ?? "")}
          onChange={(e) => onChange(e.target.value)}
        >
          <option value="">(none)</option>
          {field.options.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      );
    case "signature":
      return (
        <p id={id} className={styles.hint}>
          Signature field. To sign, use <Link href="/tools/fill-sign">Fill &amp; sign</Link>.
        </p>
      );
    case "button":
      return (
        <p id={id} className={styles.hint}>
          Button (nothing to fill).
        </p>
      );
    default:
      return (
        <input
          {...common}
          value={String(value ?? "")}
          maxLength={field.max_length ?? undefined}
          onChange={(e) => onChange(e.target.value)}
        />
      );
  }
}

/** Fill in a PDF's form fields once, or one copy per row of a spreadsheet. */
export default function FillFormTool() {
  const preview = usePdfPreview();
  const { file, total, password, setStatus } = preview;
  const [info, setInfo] = useState<FormInfo | null>(null);
  const [doc, setDoc] = useState<PDFDocumentProxy | null>(null);
  const [mode, setMode] = useState<Mode>("once");
  const [values, setValues] = useState<Record<string, Value>>({});
  const [active, setActive] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [flatten, setFlatten] = useState(false);
  const [busy, setBusy] = useState(false);
  const [sheet, setSheet] = useState<File | null>(null);
  const [report, setReport] = useState<MatchReport | null>(null);
  const [nameColumn, setNameColumn] = useState("");
  const sheetInput = useRef<HTMLInputElement>(null);

  // Load the fields (server) and the document for the preview (browser) whenever a PDF is opened.
  useEffect(() => {
    setInfo(null);
    setSheet(null);
    setReport(null);
    setActive(null);
    setPage(1);
    if (!file || !total) return;
    let cancelled = false;
    let opened: PDFDocumentProxy | null = null;
    const form = new FormData();
    form.append("file", file);
    form.append("action", "fields");
    if (password) form.append("password", password);
    setStatus({ kind: "info", text: "Reading form fields…" });
    postJson<FormInfo>(form)
      .then((data) => {
        if (cancelled) return;
        setInfo(data);
        setValues(Object.fromEntries(data.fields.map((f) => [f.name, f.value])));
        setPage(data.fields.find((f) => f.pages.length)?.pages[0] ?? 1);
        setStatus(null);
      })
      .catch((error: Error) => !cancelled && setStatus({ kind: "error", text: error.message }));
    void file
      .arrayBuffer()
      .then((bytes) => loadPdf(bytes, password || undefined))
      .then((loaded) => {
        if (cancelled) void loaded.loadingTask.destroy();
        else {
          opened = loaded;
          setDoc(loaded);
        }
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
      setDoc(null);
      if (opened) void (opened as PDFDocumentProxy).loadingTask.destroy();
    };
  }, [file, total]);

  const fields = info?.fields ?? [];
  const fillable = useMemo(() => fields.filter((f) => FILLABLE.has(f.kind) && !f.read_only), [fields]);
  const byPage = useMemo(() => {
    const groups = new Map<number, FormField[]>();
    for (const field of fields) {
      const first = field.pages[0] ?? 0;
      groups.set(first, [...(groups.get(first) ?? []), field]);
    }
    return [...groups.entries()].sort(([a], [b]) => (a || Infinity) - (b || Infinity));
  }, [fields]);
  const changed = useMemo(
    () => Object.fromEntries(fillable.filter((f) => !same(values[f.name], f.value)).map((f) => [f.name, values[f.name]])),
    [fillable, values],
  );
  const changedCount = Object.keys(changed).length;
  const missing = fillable.filter((f) => f.required && (values[f.name] === "" || values[f.name] === null || values[f.name] === false || (Array.isArray(values[f.name]) && !(values[f.name] as string[]).length)));

  function focusField(name: string) {
    const field = fields.find((f) => f.name === name);
    setActive(name);
    if (field?.pages.length && !field.pages.includes(page)) setPage(field.pages[0]);
  }

  function pick(name: string) {
    setActive(name);
    const element = document.getElementById(inputId(name));
    element?.scrollIntoView({ block: "center", behavior: "smooth" });
    element?.focus({ preventScroll: true });
  }

  async function save() {
    if (!file) return;
    setBusy(true);
    setStatus({ kind: "info", text: "Filling the form…" });
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("action", "fill");
      form.append("values", JSON.stringify(changed));
      form.append("flatten", String(flatten));
      if (password) form.append("password", password);
      const response = await fetch("/api/pdf/fill-form", { method: "POST", body: form });
      const name = `${stripPdf(file.name)}-filled.pdf`;
      const summary = response.headers.get(SUMMARY_HEADER);
      await download(response, name);
      setStatus({ kind: "ok", text: `Saved ${name}${summary ? ` (${decodeURIComponent(summary)})` : ""}` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  function downloadTemplate() {
    if (!file) return;
    const header = fillable.map((f) => csvCell(f.name)).join(",");
    const blob = new Blob(["﻿" + header + "\r\n"], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    Object.assign(document.createElement("a"), { href: url, download: `${stripPdf(file.name)}-template.csv` }).click();
    URL.revokeObjectURL(url);
  }

  async function chooseSheet(picked: File | undefined) {
    if (!file || !picked) return;
    setSheet(picked);
    setReport(null);
    setNameColumn("");
    if (!/\.(csv|xlsx)$/i.test(picked.name)) {
      setStatus({ kind: "error", text: `${picked.name} is not a .csv or .xlsx file` });
      return;
    }
    setStatus({ kind: "info", text: "Reading the spreadsheet…" });
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("action", "match");
      form.append("sheet", picked);
      if (password) form.append("password", password);
      const data = await postJson<MatchReport>(form);
      setReport(data);
      setStatus(null);
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    }
  }

  async function createMany() {
    if (!file || !sheet || !report) return;
    setBusy(true);
    setStatus({ kind: "info", text: `Creating ${plural(report.rows, "PDF")}…` });
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("action", "batch");
      form.append("sheet", sheet);
      form.append("flatten", String(flatten));
      if (nameColumn) form.append("nameColumn", nameColumn);
      if (password) form.append("password", password);
      const response = await fetch("/api/pdf/fill-form", { method: "POST", body: form });
      const name = `${stripPdf(file.name)}-filled.zip`;
      await download(response, name);
      setStatus({ kind: "ok", text: `Saved ${name} (${plural(report.rows, "PDF")})` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  const noFields = info && !info.fields.length;

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {info?.note && info.xfa !== "none" && <p className="notice">{info.note}</p>}

      {noFields && info.xfa !== "only" && (
        <div className="notice">
          <p>
            <strong>This PDF has no form fields to fill.</strong>
          </p>
          <p>
            Some forms are only drawn on the page, without fields. To type, tick or sign anywhere on such a page, use{" "}
            <Link href="/tools/fill-sign">Fill &amp; sign</Link>.
          </p>
        </div>
      )}

      {info && fields.length > 0 && (
        <>
          <div className="toolbar">
            <div className="segmented" role="radiogroup" aria-label="How to fill">
              <button role="radio" aria-checked={mode === "once"} className={mode === "once" ? "active" : ""} onClick={() => setMode("once")}>
                Fill once
              </button>
              <button role="radio" aria-checked={mode === "many"} className={mode === "many" ? "active" : ""} onClick={() => setMode("many")}>
                Fill many from a spreadsheet
              </button>
            </div>
            <label className="spec" title="Make the filled values part of the page; the fields can no longer be edited">
              <input type="checkbox" checked={flatten} onChange={(e) => setFlatten(e.target.checked)} />
              Flatten after filling
            </label>
            <span className="summary">
              {plural(fields.length, "field")}
              {mode === "once" && changedCount > 0 && <> · {plural(changedCount, "change")}</>}
            </span>
            {mode === "once" && (
              <button className="primary" disabled={busy} onClick={() => void save()}>
                {busy ? "Saving…" : "Save PDF"}
              </button>
            )}
          </div>

          {mode === "once" && (
            <div className={styles.layout}>
              <form className={styles.form} onSubmit={(e) => e.preventDefault()}>
                {missing.length > 0 && (
                  <p className={styles.hint}>
                    {plural(missing.length, "required field")} still empty. You can save anyway.
                  </p>
                )}
                {byPage.map(([pageNumber, group]) => (
                  <fieldset key={pageNumber} className={styles.group}>
                    <legend>{pageNumber ? `Page ${pageNumber}` : "Not on a page"}</legend>
                    {group.map((field) => {
                      const id = inputId(field.name);
                      const inline = field.kind === "checkbox";
                      return (
                        <div
                          key={field.name}
                          className={`${styles.field}${inline ? ` ${styles.inline}` : ""}${active === field.name ? ` ${styles.activeField}` : ""}`}
                          onFocusCapture={() => focusField(field.name)}
                        >
                          <label id={`${id}-label`} htmlFor={field.kind === "signature" || field.kind === "button" ? undefined : id} title={field.name}>
                            {labelOf(field)}
                            {field.required && <span className={styles.required}> (required)</span>}
                            {field.read_only && <span className={styles.required}> (read-only)</span>}
                          </label>
                          <FieldInput
                            field={field}
                            value={values[field.name] ?? null}
                            onFocus={() => focusField(field.name)}
                            onChange={(value) => setValues((current) => ({ ...current, [field.name]: value }))}
                          />
                        </div>
                      );
                    })}
                  </fieldset>
                ))}
              </form>

              <aside className={styles.side}>
                <div className={styles.pager}>
                  <button type="button" disabled={page <= 1} onClick={() => setPage(page - 1)} aria-label="Previous page">
                    Previous
                  </button>
                  <span>
                    Page {page} of {total}
                  </span>
                  <button type="button" disabled={page >= total} onClick={() => setPage(page + 1)} aria-label="Next page">
                    Next
                  </button>
                </div>
                <PagePreview doc={doc} page={page} fields={fields} active={active} onPick={pick} />
                <p className={styles.hint}>Click a box on the page to jump to its field.</p>
              </aside>
            </div>
          )}

          {mode === "many" && (
            <div className={styles.batch}>
              <section className={styles.panel}>
                <h3>1. Get the spreadsheet ready</h3>
                <p>
                  Each row becomes one filled PDF. Column headings are the field names (or their labels). Empty cells
                  leave a field as it is. Checkboxes take yes or no.
                </p>
                <div className={styles.row}>
                  <button type="button" className={styles.secondary} onClick={downloadTemplate}>
                    Download blank CSV template
                  </button>
                </div>
              </section>

              <section className={styles.panel}>
                <h3>2. Upload it</h3>
                <div className={styles.row}>
                  <button type="button" className={styles.secondary} onClick={() => sheetInput.current?.click()}>
                    {sheet ? "Choose another file" : "Choose CSV or Excel file"}
                  </button>
                  {sheet && <span className={styles.hint}>{sheet.name}</span>}
                  <input
                    ref={sheetInput}
                    type="file"
                    accept=".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                    hidden
                    onChange={(e) => {
                      void chooseSheet(e.target.files?.[0]);
                      e.target.value = "";
                    }}
                  />
                </div>

                {report && (
                  <>
                    <p>
                      {plural(report.rows, "row")}, {plural(report.matched.length, "matching column")}
                    </p>
                    <div className={styles.lists}>
                      <div>
                        <h4>Matched</h4>
                        {report.matched.length ? (
                          <ul>
                            {report.matched.map(({ column, field }) => (
                              <li key={column}>{column === field ? column : `${column} → ${field}`}</li>
                            ))}
                          </ul>
                        ) : (
                          <p className={styles.hint}>No column matches a field name.</p>
                        )}
                      </div>
                      {report.unmatched_columns.length > 0 && (
                        <div>
                          <h4>Columns that match no field (ignored)</h4>
                          <ul>
                            {report.unmatched_columns.map((c) => (
                              <li key={c}>{c}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                      {report.uncovered_fields.length > 0 && (
                        <div>
                          <h4>Fields with no column (left as they are)</h4>
                          <ul>
                            {report.uncovered_fields.map((f) => (
                              <li key={f}>{f}</li>
                            ))}
                          </ul>
                        </div>
                      )}
                    </div>
                    {report.problems.length > 0 && (
                      <ul className={styles.problems} role="alert">
                        {report.problems.map((p) => (
                          <li key={p}>{p}</li>
                        ))}
                      </ul>
                    )}
                  </>
                )}
              </section>

              {report && (
                <section className={styles.panel}>
                  <h3>3. Create the PDFs</h3>
                  <label className={styles.select}>
                    Name each file from
                    <select value={nameColumn} onChange={(e) => setNameColumn(e.target.value)}>
                      <option value="">Row number ({stripPdf(file?.name ?? "form")}-001.pdf, …)</option>
                      {report.columns.map((c) => (
                        <option key={c} value={c}>
                          Column: {c}
                        </option>
                      ))}
                    </select>
                  </label>
                  <div className={styles.row}>
                    <button
                      className="primary"
                      disabled={busy || !report.rows || !report.matched.length || report.problems.length > 0}
                      onClick={() => void createMany()}
                    >
                      {busy ? "Creating…" : `Create ${plural(report.rows, "PDF")} (.zip)`}
                    </button>
                    {report.problems.length > 0 && <span className={styles.hint}>Fix the rows above first.</span>}
                  </div>
                </section>
              )}
            </div>
          )}
        </>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
