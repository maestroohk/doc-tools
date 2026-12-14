"use client";

import { useMemo, useState } from "react";
import { usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import { PagesField, cleanSpec, describeSize, outputName, selectedCount, submit, usePageSizes } from "./edit-shared";
import styles from "./edit-shared.module.css";

type Fit = "contain" | "cover" | "stretch";
type Orientation = "auto" | "portrait" | "landscape";
type Unit = "mm" | "in" | "pt";

const PRESETS = [
  { value: "a4", label: "A4", width: 595.28, height: 841.89 },
  { value: "letter", label: "Letter", width: 612, height: 792 },
  { value: "legal", label: "Legal", width: 612, height: 1008 },
  { value: "a3", label: "A3", width: 841.89, height: 1190.55 },
  { value: "a5", label: "A5", width: 419.53, height: 595.28 },
];
const FITS: { value: Fit; label: string; title: string }[] = [
  { value: "contain", label: "Fit", title: "The whole page fits, with white space if the shape differs" },
  { value: "cover", label: "Fill", title: "Fills the new page; edges that don't fit are trimmed" },
  { value: "stretch", label: "Stretch", title: "Fills the new page exactly, distorting the content" },
];
const POINTS: Record<Unit, number> = { mm: 72 / 25.4, in: 72, pt: 1 };

/** Change the paper size of pages, scaling the content to fit. */
export default function ResizeTool() {
  const preview = usePdfPreview(() => setPages(""));
  const { file, total, setStatus } = preview;
  const sizes = usePageSizes(preview);
  const [preset, setPreset] = useState<string>("a4");
  const [customW, setCustomW] = useState(210);
  const [customH, setCustomH] = useState(297);
  const [unit, setUnit] = useState<Unit>("mm");
  const [fit, setFit] = useState<Fit>("contain");
  const [orientation, setOrientation] = useState<Orientation>("auto");
  const [pages, setPages] = useState("");
  const [busy, setBusy] = useState(false);

  const current = useMemo(() => {
    const counts = new Map<string, number>();
    for (const size of sizes) counts.set(describeSize(size), (counts.get(describeSize(size)) ?? 0) + 1);
    return [...counts.entries()].sort((a, b) => b[1] - a[1]);
  }, [sizes]);

  const custom = preset === "custom";
  const customOk = customW > 0 && customH > 0 && customW * POINTS[unit] >= 36 && customH * POINTS[unit] >= 36;
  const target = custom
    ? { width: customW * POINTS[unit], height: customH * POINTS[unit] }
    : PRESETS.find((p) => p.value === preset)!;
  const [short, long] = [Math.min(target.width, target.height), Math.max(target.width, target.height)];
  const targetText =
    orientation === "auto"
      ? `${describeSize({ width: short, height: long }).replace(" portrait", "")}, turned to match each page`
      : describeSize(orientation === "portrait" ? { width: short, height: long } : { width: long, height: short });
  const count = selectedCount(pages, total);

  async function apply() {
    const spec = cleanSpec(pages, total);
    if (spec === null) return setStatus({ kind: "error", text: "Those pages aren't in this PDF" });
    setBusy(true);
    setStatus({ kind: "info", text: `Resizing ${count} page${count === 1 ? "" : "s"}…` });
    const form = new FormData();
    form.append("size", custom ? `${customW}x${customH}${unit}` : preset);
    form.append("fit", fit);
    form.append("orientation", orientation);
    form.append("pages", spec);
    await submit(preview, "/api/pdf/resize", form, outputName(file, "resized"), `resized ${count} of ${total} pages`);
    setBusy(false);
  }

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <div className={styles.controls} style={{ marginTop: 16 }}>
          <div className={styles.row}>
            <span className={styles.label}>Now</span>
            {current.length ? (
              <ul className={styles.sizes}>
                {current.slice(0, 5).map(([name, n]) => (
                  <li key={name}>
                    {name}: {n} page{n === 1 ? "" : "s"}
                  </li>
                ))}
                {current.length > 5 && <li>and {current.length - 5} other sizes</li>}
              </ul>
            ) : (
              <span className={styles.hint}>Reading page sizes…</span>
            )}
          </div>
          <div className={styles.row}>
            <span className={styles.label}>New size</span>
            <div className="segmented" role="radiogroup" aria-label="Page size">
              {[...PRESETS, { value: "custom", label: "Custom" }].map((item) => (
                <button key={item.value} role="radio" aria-checked={preset === item.value} className={preset === item.value ? "active" : ""} onClick={() => setPreset(item.value)}>
                  {item.label}
                </button>
              ))}
            </div>
          </div>
          {custom && (
            <div className={styles.row}>
              <span className={styles.label} />
              <input type="number" aria-label="Width" min={0} step="any" value={customW} onChange={(e) => setCustomW(Number(e.target.value))} />
              ×
              <input type="number" aria-label="Height" min={0} step="any" value={customH} onChange={(e) => setCustomH(Number(e.target.value))} />
              <select value={unit} aria-label="Unit" onChange={(e) => setUnit(e.target.value as Unit)}>
                <option value="mm">mm</option>
                <option value="in">in</option>
                <option value="pt">pt</option>
              </select>
            </div>
          )}
          <div className={styles.row}>
            <span className={styles.label}>Content</span>
            <div className="segmented" role="radiogroup" aria-label="Fit">
              {FITS.map((item) => (
                <button key={item.value} title={item.title} role="radio" aria-checked={fit === item.value} className={fit === item.value ? "active" : ""} onClick={() => setFit(item.value)}>
                  {item.label}
                </button>
              ))}
            </div>
          </div>
          <p className={styles.hint}>{FITS.find((f) => f.value === fit)?.title}.</p>
          <div className={styles.row}>
            <span className={styles.label}>Orientation</span>
            <div className="segmented" role="radiogroup" aria-label="Orientation">
              {(["auto", "portrait", "landscape"] as Orientation[]).map((value) => (
                <button key={value} role="radio" aria-checked={orientation === value} className={orientation === value ? "active" : ""} onClick={() => setOrientation(value)}>
                  {value === "auto" ? "Match each page" : value.charAt(0).toUpperCase() + value.slice(1)}
                </button>
              ))}
            </div>
          </div>
          <div className={styles.row}>
            <PagesField value={pages} onChange={setPages} total={total} />
          </div>
          <p className={styles.hint}>
            {count} page{count === 1 ? "" : "s"} become {customOk || !custom ? targetText : "…"}.
          </p>
          <div className={styles.actions}>
            <button className="primary" disabled={busy || !count || (custom && !customOk)} onClick={apply}>
              {busy ? "Working…" : "Resize"}
            </button>
          </div>
        </div>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
