"use client";

import { useState } from "react";
import { usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import { PagePreview, PagesField, cleanSpec, outputName, selectedCount, submit, usePageSizes, type PageSize } from "./edit-shared";
import styles from "./edit-shared.module.css";

type Mode = "manual" | "auto";
type Unit = "mm" | "pt" | "in";
type Side = "top" | "right" | "bottom" | "left";

const SIDES: Side[] = ["top", "right", "bottom", "left"];
const POINTS: Record<Unit, number> = { mm: 72 / 25.4, in: 72, pt: 1 };

/** Trim page margins by hand (with a preview of the crop box) or automatically to the content. */
export default function CropTool() {
  const preview = usePdfPreview(() => setPages(""));
  const { file, total, setStatus } = preview;
  const sizes = usePageSizes(preview);
  const [mode, setMode] = useState<Mode>("manual");
  const [unit, setUnit] = useState<Unit>("mm");
  const [margins, setMargins] = useState<Record<Side, number>>({ top: 10, right: 10, bottom: 10, left: 10 });
  const [padding, setPadding] = useState(5);
  const [pages, setPages] = useState("");
  const [busy, setBusy] = useState(false);

  const count = selectedCount(pages, total);
  const factor = POINTS[unit];
  const page1 = sizes[0];
  const valid = SIDES.every((side) => Number.isFinite(margins[side]) && margins[side] >= 0);
  const leavesSomething =
    !page1 ||
    ((margins.left + margins.right) * factor < page1.width - 1 && (margins.top + margins.bottom) * factor < page1.height - 1);

  function changeUnit(next: Unit) {
    // Keep the same physical margins when switching units.
    const ratio = POINTS[unit] / POINTS[next];
    const round = (v: number) => Math.round(v * ratio * 100) / 100;
    setMargins((m) => ({ top: round(m.top), right: round(m.right), bottom: round(m.bottom), left: round(m.left) }));
    setPadding((p) => round(p));
    setUnit(next);
  }

  async function apply() {
    const spec = cleanSpec(pages, total);
    if (spec === null) return setStatus({ kind: "error", text: "Those pages aren't in this PDF" });
    setBusy(true);
    setStatus({ kind: "info", text: mode === "auto" ? "Finding the content on each page…" : "Cropping…" });
    const form = new FormData();
    form.append("mode", mode);
    form.append("unit", unit);
    form.append("margins", SIDES.map((side) => margins[side]).join(","));
    form.append("padding", String(padding));
    form.append("pages", spec);
    await submit(preview, "/api/pdf/crop", form, outputName(file, "cropped"), `cropped ${count} of ${total} pages`);
    setBusy(false);
  }

  const overlay = (scale: number, page: PageSize) => {
    if (mode !== "manual" || !valid) return null;
    const px = (v: number) => v * factor * scale;
    const width = Math.max(0, page.width * scale - px(margins.left) - px(margins.right));
    const height = Math.max(0, page.height * scale - px(margins.top) - px(margins.bottom));
    return <div className={styles.cropRect} style={{ left: px(margins.left), top: px(margins.top), width, height }} />;
  };

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <div className={styles.layout} style={{ marginTop: 16 }}>
          <div className={styles.controls}>
            <div className={styles.row}>
              <span className={styles.label}>Crop</span>
              <div className="segmented" role="radiogroup" aria-label="Crop mode">
                {(["manual", "auto"] as Mode[]).map((value) => (
                  <button key={value} role="radio" aria-checked={mode === value} className={mode === value ? "active" : ""} onClick={() => setMode(value)}>
                    {value === "manual" ? "Set margins" : "Automatic"}
                  </button>
                ))}
              </div>
            </div>

            {mode === "manual" ? (
              <>
                {SIDES.map((side) => (
                  <div key={side} className={styles.row}>
                    <label className={styles.label} htmlFor={`crop-${side}`}>
                      {side.charAt(0).toUpperCase() + side.slice(1)}
                    </label>
                    <input
                      id={`crop-${side}`}
                      type="number"
                      min={0}
                      step="any"
                      value={margins[side]}
                      onChange={(e) => setMargins((m) => ({ ...m, [side]: Number(e.target.value) }))}
                    />
                    <span className={styles.value}>{unit}</span>
                  </div>
                ))}
                <p className={styles.hint}>Trimmed from each side of the page as it is shown.</p>
              </>
            ) : (
              <>
                <div className={styles.row}>
                  <label className={styles.label} htmlFor="crop-padding">Padding</label>
                  <input id="crop-padding" type="number" min={0} step="any" value={padding} onChange={(e) => setPadding(Number(e.target.value))} />
                  <span className={styles.value}>{unit}</span>
                </div>
                <p className={styles.hint}>
                  Each page is cropped to the area that has ink on it, plus the padding. Blank pages are left as they are.
                </p>
              </>
            )}

            <div className={styles.row}>
              <label className={styles.label} htmlFor="crop-unit">Unit</label>
              <select id="crop-unit" value={unit} onChange={(e) => changeUnit(e.target.value as Unit)}>
                <option value="mm">mm</option>
                <option value="pt">pt</option>
                <option value="in">in</option>
              </select>
            </div>
            <div className={styles.row}>
              <PagesField value={pages} onChange={setPages} total={total} />
            </div>
            {mode === "manual" && valid && !leavesSomething && <p className="error-text">Those margins would remove the whole page.</p>}
            <p className={styles.hint}>The full page is kept in the file, so the crop can be undone later.</p>
            <div className={styles.actions}>
              <button
                className="primary"
                disabled={busy || !count || (mode === "manual" ? !valid || !leavesSomething : !(padding >= 0))}
                onClick={apply}
              >
                {busy ? "Working…" : "Crop"}
              </button>
              <span className="summary">{count} of {total} pages</span>
            </div>
          </div>

          {mode === "manual" && <PagePreview preview={preview} size={page1} overlay={overlay} caption="Page 1 with the area that is kept" />}
        </div>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
