"use client";

import { useEffect, useMemo, useState, type CSSProperties, type ReactNode } from "react";
import { usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import { PagePreview, PagesField, cleanSpec, measure, outputName, selectedCount, submit, usePageSizes, type PageSize } from "./edit-shared";
import styles from "./edit-shared.module.css";

type Kind = "text" | "image";
type Position = "top-left" | "top" | "top-right" | "center" | "bottom-left" | "bottom" | "bottom-right";

const PRESETS = ["CONFIDENTIAL", "DRAFT", "COPY", "PAID", "APPROVED"];
const GRID: (Position | null)[] = ["top-left", "top", "top-right", null, "center", null, "bottom-left", "bottom", "bottom-right"];
const CAP_HEIGHT = 0.718;

function rotatedSize(w: number, h: number, angle: number): [number, number] {
  const r = (angle * Math.PI) / 180;
  const c = Math.abs(Math.cos(r));
  const s = Math.abs(Math.sin(r));
  return [w * c + h * s, w * s + h * c];
}

/** Centre of a box placed at `position`, in PDF points with y up (same rule as doctools/pdf/edit.py). */
function anchor(position: Position, page: PageSize, boxW: number, boxH: number): [number, number] {
  const margin = 0.05 * Math.min(page.width, page.height);
  const x = position.endsWith("left") ? margin + boxW / 2 : position.endsWith("right") ? page.width - margin - boxW / 2 : page.width / 2;
  const y = position.startsWith("top") ? page.height - margin - boxH / 2 : position.startsWith("bottom") ? margin + boxH / 2 : page.height / 2;
  return [x, y];
}

/** Watermark text or image across pages. The preview approximates the result; the server draws the real one. */
export default function WatermarkTool() {
  const preview = usePdfPreview(() => setPages(""));
  const { file, total, setStatus } = preview;
  const sizes = usePageSizes(preview);
  const [kind, setKind] = useState<Kind>("text");
  const [text, setText] = useState("CONFIDENTIAL");
  const [image, setImage] = useState<File | null>(null);
  const [imageUrl, setImageUrl] = useState<string | null>(null);
  const [imageAspect, setImageAspect] = useState(1);
  const [opacity, setOpacity] = useState(0.25);
  const [angle, setAngle] = useState(45);
  const [autoSize, setAutoSize] = useState(false);
  const [size, setSize] = useState(60);
  const [color, setColor] = useState("#c8102e");
  const [position, setPosition] = useState<Position>("center");
  const [tile, setTile] = useState(false);
  const [behind, setBehind] = useState(false);
  const [pages, setPages] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!image) return setImageUrl(null);
    const url = URL.createObjectURL(image);
    setImageUrl(url);
    const probe = new Image();
    probe.onload = () => setImageAspect(probe.naturalWidth / Math.max(1, probe.naturalHeight));
    probe.src = url;
    return () => URL.revokeObjectURL(url);
  }, [image]);

  // Text size is in points; image size is a percentage of the page width.
  function switchKind(next: Kind) {
    setKind(next);
    setSize(next === "text" ? 60 : 40);
  }

  const count = selectedCount(pages, total);
  const ready = kind === "text" ? text.trim().length > 0 : image !== null;

  async function apply() {
    const spec = cleanSpec(pages, total);
    if (spec === null) return setStatus({ kind: "error", text: "Those pages aren't in this PDF" });
    setBusy(true);
    setStatus({ kind: "info", text: `Stamping ${count} page${count === 1 ? "" : "s"}…` });
    const form = new FormData();
    if (kind === "text") form.append("text", text.trim());
    else if (image) form.append("image", image);
    form.append("opacity", String(opacity));
    form.append("angle", String(angle));
    form.append("size", kind === "text" && autoSize ? "auto" : String(size));
    form.append("color", color);
    form.append("position", tile ? "tile" : position);
    form.append("behind", String(behind));
    form.append("pages", spec);
    await submit(preview, "/api/pdf/watermark", form, outputName(file, "watermarked"), `watermarked ${count} of ${total} pages`);
    setBusy(false);
  }

  const overlay = useMemo(
    () => (scale: number, page: PageSize): ReactNode => {
      const base: CSSProperties = { opacity, color };
      if (kind === "image" && !imageUrl) return null;
      // Mark size in points.
      let markW: number;
      let markH: number;
      let fontSize = 0;
      if (kind === "text") {
        const unitW = Math.max(measure(text.trim() || " ", true), 0.01);
        fontSize = size;
        if (autoSize) {
          if (tile) fontSize = (0.3 * page.width) / unitW;
          else {
            const [bw, bh] = rotatedSize(unitW, CAP_HEIGHT, angle);
            fontSize = 0.9 * Math.min(page.width / bw, page.height / bh);
          }
        }
        markW = unitW * fontSize;
        markH = CAP_HEIGHT * fontSize;
      } else {
        markW = (page.width * size) / 100;
        markH = markW / imageAspect;
      }
      const mark = (style: CSSProperties, key?: number) =>
        kind === "text" ? (
          <span key={key} className={styles.stamp} style={{ ...style, fontSize: fontSize * scale, fontWeight: 700 }}>
            {text.trim()}
          </span>
        ) : (
          <img key={key} src={imageUrl!} alt="" className={styles.stamp} style={{ ...style, width: markW * scale, height: markH * scale }} />
        );

      if (tile) {
        const stepX = kind === "text" ? markW + 2 * fontSize : markW * 1.5;
        const stepY = kind === "text" ? 3 * fontSize : markH * 1.5;
        const reach = Math.hypot(page.width, page.height) / 2 + Math.max(stepX, stepY);
        const cols = Math.min(30, Math.ceil(reach / stepX));
        const rows = Math.min(60, Math.ceil(reach / stepY));
        const marks: ReactNode[] = [];
        for (let row = -rows; row <= rows; row++) {
          for (let col = -cols; col <= cols; col++) {
            const x = col * stepX + (row % 2 ? stepX / 2 : 0);
            marks.push(mark({ left: x * scale, top: -row * stepY * scale, transform: "translate(-50%, -50%)" }, marks.length));
          }
        }
        return (
          <div
            style={{ ...base, position: "absolute", left: "50%", top: "50%", width: 0, height: 0, transform: `rotate(${-angle}deg)` }}
          >
            {marks}
          </div>
        );
      }
      const [boxW, boxH] = rotatedSize(markW, markH, angle);
      const [cx, cy] = anchor(position, page, boxW, boxH);
      return mark({
        ...base,
        left: cx * scale,
        top: (page.height - cy) * scale,
        transform: `translate(-50%, -50%) rotate(${-angle}deg)`,
      });
    },
    [kind, text, imageUrl, imageAspect, opacity, angle, autoSize, size, color, position, tile],
  );

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <div className={styles.layout} style={{ marginTop: 16 }}>
          <div className={styles.controls}>
            <div className={styles.row}>
              <span className={styles.label}>Stamp</span>
              <div className="segmented" role="radiogroup" aria-label="Watermark kind">
                {(["text", "image"] as Kind[]).map((value) => (
                  <button key={value} role="radio" aria-checked={kind === value} className={kind === value ? "active" : ""} onClick={() => switchKind(value)}>
                    {value === "text" ? "Text" : "Image"}
                  </button>
                ))}
              </div>
            </div>

            {kind === "text" ? (
              <>
                <div className={styles.row}>
                  <label className={styles.label} htmlFor="wm-text">Text</label>
                  <input id="wm-text" type="text" value={text} maxLength={200} onChange={(e) => setText(e.target.value)} />
                </div>
                <div className={styles.row}>
                  <span className={styles.label} />
                  <div className="segmented small">
                    {PRESETS.map((preset) => (
                      <button key={preset} className={text === preset ? "active" : ""} onClick={() => setText(preset)}>
                        {preset.charAt(0) + preset.slice(1).toLowerCase()}
                      </button>
                    ))}
                  </div>
                </div>
                <div className={styles.row}>
                  <label className={styles.label} htmlFor="wm-color">Colour</label>
                  <input id="wm-color" type="color" value={color} onChange={(e) => setColor(e.target.value)} />
                  <span className={styles.value}>{color}</span>
                </div>
              </>
            ) : (
              <div className={styles.row}>
                <label className={styles.label} htmlFor="wm-image">Image</label>
                <input id="wm-image" type="file" accept="image/png,image/jpeg" onChange={(e) => setImage(e.target.files?.[0] ?? null)} />
              </div>
            )}

            <div className={styles.row}>
              <label className={styles.label} htmlFor="wm-opacity">Opacity</label>
              <input id="wm-opacity" type="range" min={0.05} max={1} step={0.05} value={opacity} onChange={(e) => setOpacity(Number(e.target.value))} />
              <span className={styles.value}>{Math.round(opacity * 100)}%</span>
            </div>
            <div className={styles.row}>
              <label className={styles.label} htmlFor="wm-angle">Angle</label>
              <input id="wm-angle" type="range" min={-90} max={90} step={5} value={angle} onChange={(e) => setAngle(Number(e.target.value))} />
              <span className={styles.value}>{angle}°</span>
            </div>
            <div className={styles.row}>
              <label className={styles.label} htmlFor="wm-size">Size</label>
              {kind === "text" ? (
                <input id="wm-size" type="range" min={8} max={200} step={2} value={size} disabled={autoSize} onChange={(e) => setSize(Number(e.target.value))} />
              ) : (
                <input id="wm-size" type="range" min={5} max={100} step={5} value={size} onChange={(e) => setSize(Number(e.target.value))} />
              )}
              <span className={styles.value}>{kind === "text" ? (autoSize ? "fit" : `${size} pt`) : `${size}%`}</span>
              {kind === "text" && (
                <label className="spec">
                  <input type="checkbox" checked={autoSize} onChange={(e) => setAutoSize(e.target.checked)} />
                  Fit to page
                </label>
              )}
            </div>
            <div className={styles.row}>
              <span className={styles.label}>Position</span>
              <div className={styles.positions} role="radiogroup" aria-label="Position">
                {GRID.map((cell, i) =>
                  cell ? (
                    <button key={cell} role="radio" aria-label={cell.replace("-", " ")} title={cell.replace("-", " ")} aria-checked={!tile && position === cell} disabled={tile} onClick={() => setPosition(cell)} />
                  ) : (
                    <span key={`empty-${i}`} className={styles.empty} />
                  ),
                )}
              </div>
              <label className="spec">
                <input type="checkbox" checked={tile} onChange={(e) => setTile(e.target.checked)} />
                Repeat across the page
              </label>
            </div>
            <div className={styles.row}>
              <span className={styles.label}>Layer</span>
              <label className="spec">
                <input type="checkbox" checked={behind} onChange={(e) => setBehind(e.target.checked)} />
                Put it behind the page content
              </label>
            </div>
            <div className={styles.row}>
              <PagesField value={pages} onChange={setPages} total={total} />
            </div>
            {kind === "text" && <p className={styles.hint}>Latin letters, digits and common punctuation only.</p>}
            <div className={styles.actions}>
              <button className="primary" disabled={busy || !ready || !count} onClick={apply}>
                {busy ? "Working…" : "Apply"}
              </button>
              <span className="summary">{count} of {total} pages</span>
            </div>
          </div>

          <PagePreview preview={preview} size={sizes[0]} overlay={overlay} caption="Preview of page 1 (approximate)" />
        </div>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
