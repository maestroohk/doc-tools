"use client";

import { useState } from "react";
import { download, usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import styles from "./tables.module.css";

type Strategy = "lines" | "text";
type Format = "xlsx" | "csv";
type Found = {
  pages: number;
  tables: { name: string; page: number; index: number; rows: number; columns: number; preview: string[][] }[];
  warnings: string[];
  message: string;
};

const STRATEGIES: { value: Strategy; label: string; title: string }[] = [
  { value: "lines", label: "Ruled tables", title: "Tables drawn with lines between rows and columns" },
  { value: "text", label: "Tables without lines", title: "Columns lined up with spaces only; may also pick up ordinary text" },
];

const FORMATS: { value: Format; label: string; title: string }[] = [
  { value: "xlsx", label: "Excel workbook", title: "One sheet per table, plus a summary sheet" },
  { value: "csv", label: "CSV files (.zip)", title: "One CSV file per table" },
];

/** Finds tables in a PDF, previews them, and saves them as Excel or CSV. */
export default function TablesTool() {
  const [strategy, setStrategy] = useState<Strategy>("lines");
  const [format, setFormat] = useState<Format>("xlsx");
  const [pages, setPages] = useState("");
  const [found, setFound] = useState<Found | null>(null);
  const [busy, setBusy] = useState<"" | "find" | "export">("");
  const preview = usePdfPreview(() => setFound(null));
  const { file, total, password, setStatus } = preview;

  function form(action: "preview" | "export") {
    const data = new FormData();
    data.append("file", file!);
    data.append("action", action);
    data.append("strategy", strategy);
    data.append("format", format);
    if (pages.trim()) data.append("pages", pages.trim());
    if (password) data.append("password", password);
    return data;
  }

  async function find() {
    if (!file) return;
    setBusy("find");
    setFound(null);
    setStatus({ kind: "info", text: "Looking for tables…" });
    try {
      const response = await fetch("/api/pdf/tables", { method: "POST", body: form("preview") });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error ?? response.statusText);
      const result = data as Found;
      setFound(result);
      const count = result.tables.length;
      setStatus(
        count
          ? { kind: "ok", text: `Found ${count} table${count === 1 ? "" : "s"}` }
          : { kind: "info", text: result.message || "No tables found" },
      );
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy("");
    }
  }

  async function save() {
    if (!file) return;
    setBusy("export");
    setStatus({ kind: "info", text: "Saving tables…" });
    try {
      const name = `${file.name.replace(/\.pdf$/i, "")}-tables.${format === "xlsx" ? "xlsx" : "zip"}`;
      await download(await fetch("/api/pdf/tables", { method: "POST", body: form("export") }), name);
      setStatus({ kind: "ok", text: `Saved ${name}` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy("");
    }
  }

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <>
          <div className="toolbar">
            <div className="segmented" role="radiogroup" aria-label="Kind of table">
              {STRATEGIES.map(({ value, label, title }) => (
                <button
                  key={value}
                  title={title}
                  role="radio"
                  aria-checked={strategy === value}
                  className={strategy === value ? "active" : ""}
                  onClick={() => {
                    setStrategy(value);
                    setFound(null);
                  }}
                >
                  {label}
                </button>
              ))}
            </div>
            <label className="spec">
              Pages
              <input
                value={pages}
                placeholder={`all ${total}`}
                onChange={(event) => {
                  setPages(event.target.value);
                  setFound(null);
                }}
              />
            </label>
            <span className="summary" />
            <button className={found?.tables.length ? "" : "primary"} disabled={!!busy} onClick={find}>
              {busy === "find" ? "Looking…" : "Find tables"}
            </button>
          </div>

          {found && found.warnings.map((warning) => (
            <p key={warning} className="notice">
              {warning}
            </p>
          ))}

          {found && found.tables.length > 0 && (
            <>
              <div className="toolbar">
                <div className="segmented" role="radiogroup" aria-label="Save as">
                  {FORMATS.map(({ value, label, title }) => (
                    <button
                      key={value}
                      title={title}
                      role="radio"
                      aria-checked={format === value}
                      className={format === value ? "active" : ""}
                      onClick={() => setFormat(value)}
                    >
                      {label}
                    </button>
                  ))}
                </div>
                <span className="summary">
                  {found.tables.length} table{found.tables.length === 1 ? "" : "s"} found
                </span>
                <button className="primary" disabled={!!busy} onClick={save}>
                  {busy === "export" ? "Saving…" : "Download"}
                </button>
              </div>

              <div className={styles.list}>
                {found.tables.map((table) => (
                  <figure key={table.name} className={styles.table}>
                    <figcaption>
                      <strong>
                        Page {table.page}, table {table.index}
                      </strong>
                      <span>
                        {table.rows} rows × {table.columns} columns
                        {format === "xlsx" ? ` · sheet ${table.name}` : ""}
                      </span>
                    </figcaption>
                    <div className={styles.scroll}>
                      <table>
                        <tbody>
                          {table.preview.map((row, r) => (
                            <tr key={r}>
                              {row.map((cell, c) =>
                                r === 0 ? <th key={c}>{cell}</th> : <td key={c}>{cell}</td>,
                              )}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    {table.rows > table.preview.length && (
                      <p className={styles.more}>and {table.rows - table.preview.length} more rows</p>
                    )}
                  </figure>
                ))}
              </div>
            </>
          )}
        </>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
