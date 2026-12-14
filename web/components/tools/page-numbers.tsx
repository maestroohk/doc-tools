"use client";

import { useState } from "react";
import { usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import { PagePreview, PagesField, cleanSpec, measure, outputName, submit, usePageSizes, type PageSize } from "./edit-shared";
import styles from "./edit-shared.module.css";

type Position = "top-left" | "top-center" | "top-right" | "bottom-left" | "bottom-center" | "bottom-right";

const FORMATS: { label: string; format: string | null }[] = [
  { label: "1", format: "{n}" },
  { label: "Page 1", format: "Page {n}" },
  { label: "Page 1 of 9", format: "Page {n} of {total}" },
  { label: "1 / 9", format: "{n} / {total}" },
  { label: "Bates", format: null },
];
const POSITIONS: Position[] = ["top-left", "top-center", "top-right", "bottom-left", "bottom-center", "bottom-right"];
const MARGIN = 36;
const CAP_HEIGHT = 0.718;
const DESCENT = 0.207;

/** Page numbers, "Page n of N" footers or Bates numbers. */
export default function PageNumbersTool() {
  const preview = usePdfPreview(() => setPages(""));
  const { file, total, setStatus } = preview;
  const sizes = usePageSizes(preview);
  const [format, setFormat] = useState<string | null>("Page {n} of {total}");
  const [custom, setCustom] = useState("Page {n} of {total}");
  const [prefix, setPrefix] = useState("DOC");
  const [digits, setDigits] = useState(6);
  const [position, setPosition] = useState<Position>("bottom-center");
  const [start, setStart] = useState(1);
  const [skipFirst, setSkipFirst] = useState(false);
  const [size, setSize] = useState(10);
  const [pages, setPages] = useState("");
  const [busy, setBusy] = useState(false);

  const bates = format === null;
  const pattern = format ?? "";
  const validStart = Number.isInteger(start) && start >= 0;

  /** Same rule as the CLI: every page counts, {total} is the number of the last page. */
  function label(page: number): string {
    const n = start + page - 1;
    if (bates) return `${prefix}${String(n).padStart(digits, "0")}`;
    return pattern.replaceAll("{n}", String(n)).replaceAll("{total}", String(start + total - 1));
  }

  async function apply() {
    const spec = cleanSpec(pages, total);
    if (spec === null) return setStatus({ kind: "error", text: "Those pages aren't in this PDF" });
    setBusy(true);
    setStatus({ kind: "info", text: "Adding numbers…" });
    const form = new FormData();
    if (bates) {
      form.append("bates", prefix);
      form.append("digits", String(digits));
    } else form.append("format", pattern);
    form.append("position", position);
    form.append("start", String(start));
    form.append("skipFirst", String(skipFirst));
    form.append("size", String(size));
    form.append("pages", spec);
    await submit(preview, "/api/pdf/page-numbers", form, outputName(file, "numbered"), "numbered");
    setBusy(false);
  }

  const firstShown = skipFirst ? 2 : 1;
  const overlay = (scale: number, page: PageSize) => {
    if (skipFirst) return null;
    const text = label(1);
    const width = measure(text) * size;
    const [vertical, horizontal] = position.split("-");
    const x = horizontal === "left" ? MARGIN : horizontal === "right" ? page.width - MARGIN - width : (page.width - width) / 2;
    const baseline = vertical === "top" ? page.height - MARGIN - CAP_HEIGHT * size : MARGIN + DESCENT * size;
    return (
      <span
        className={styles.stamp}
        style={{ left: x * scale, top: (page.height - baseline - CAP_HEIGHT * size) * scale, fontSize: size * scale, color: "#000" }}
      >
        {text}
      </span>
    );
  };

  const formatOk = bates ? /^[A-Za-z0-9_.-]*$/.test(prefix) : pattern.includes("{n}");

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <div className={styles.layout} style={{ marginTop: 16 }}>
          <div className={styles.controls}>
            <div className={styles.row}>
              <span className={styles.label}>Format</span>
              <div className="segmented small" role="radiogroup" aria-label="Format">
                {FORMATS.map((item) => (
                  <button
                    key={item.label}
                    role="radio"
                    aria-checked={format === item.format}
                    className={format === item.format ? "active" : ""}
                    onClick={() => {
                      setFormat(item.format);
                      if (item.format) setCustom(item.format);
                      setPosition(item.format === null ? "bottom-right" : position);
                    }}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
            </div>
            {bates ? (
              <div className={styles.row}>
                <label className={styles.label} htmlFor="pn-prefix">Prefix</label>
                <input id="pn-prefix" type="text" value={prefix} maxLength={50} onChange={(e) => setPrefix(e.target.value)} />
                <label className="spec">
                  Digits
                  <input type="number" min={1} max={12} value={digits} onChange={(e) => setDigits(Math.min(12, Math.max(1, Number(e.target.value) || 1)))} />
                </label>
              </div>
            ) : (
              <div className={styles.row}>
                <label className={styles.label} htmlFor="pn-format">Text</label>
                <input
                  id="pn-format"
                  type="text"
                  value={custom}
                  maxLength={200}
                  onChange={(e) => {
                    setCustom(e.target.value);
                    setFormat(e.target.value);
                  }}
                />
              </div>
            )}
            {!bates && <p className={styles.hint}>{"{n}"} is the page number, {"{total}"} the last page number.</p>}
            <div className={styles.row}>
              <span className={styles.label}>Position</span>
              <div className={styles.positions} role="radiogroup" aria-label="Position">
                {POSITIONS.map((value) => (
                  <button key={value} role="radio" aria-label={value.replace("-", " ")} title={value.replace("-", " ")} aria-checked={position === value} onClick={() => setPosition(value)} />
                ))}
              </div>
            </div>
            <div className={styles.row}>
              <label className={styles.label} htmlFor="pn-start">Start at</label>
              <input id="pn-start" type="number" min={0} value={start} onChange={(e) => setStart(Math.floor(Number(e.target.value)))} />
              <label className="spec" title="Page 1 gets no number but still counts, so page 2 shows the second number">
                <input type="checkbox" checked={skipFirst} onChange={(e) => setSkipFirst(e.target.checked)} />
                Skip the first page
              </label>
            </div>
            <div className={styles.row}>
              <label className={styles.label} htmlFor="pn-size">Font size</label>
              <input id="pn-size" type="number" min={4} max={72} value={size} onChange={(e) => setSize(Number(e.target.value))} />
              <span className={styles.value}>pt</span>
            </div>
            <div className={styles.row}>
              <PagesField value={pages} onChange={setPages} total={total} label="Print on pages" />
            </div>
            {formatOk && validStart && (
              <p className={styles.hint}>
                Page {firstShown} will read “{label(firstShown)}”
                {total > firstShown && <> and page {total} “{label(total)}”</>}.
                {skipFirst && " Page 1 is left blank but still counted."}
              </p>
            )}
            <div className={styles.actions}>
              <button className="primary" disabled={busy || !formatOk || !validStart || size < 4 || size > 72} onClick={apply}>
                {busy ? "Working…" : "Add numbers"}
              </button>
            </div>
          </div>

          <PagePreview preview={preview} size={sizes[0]} overlay={overlay} caption="Preview of page 1 (approximate)" />
        </div>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
