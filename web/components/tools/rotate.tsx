"use client";

import { useEffect, useMemo, useState } from "react";
import LazyThumb from "@/components/LazyThumb";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import { TileSizeControl, useTileSize } from "@/components/TileSize";
import { download, usePdfPreview } from "@/lib/usePdfPreview";
import styles from "./rotate.module.css";

/** {1: 90, 2: 90, 3: 90, 5: 180} -> "1-3:90,5:180": consecutive pages with the same angle share a range. */
function toAngleSpec(angles: Record<number, number>, total: number): string {
  const parts: string[] = [];
  for (let n = 1; n <= total; n++) {
    const angle = angles[n] ?? 0;
    if (!angle) continue;
    const start = n;
    while (n < total && (angles[n + 1] ?? 0) === angle) n++;
    parts.push(`${start === n ? start : `${start}-${n}`}:${angle}`);
  }
  return parts.join(",");
}

const LABELS: Record<number, string> = { 90: "Turned right", 180: "Turned upside down", 270: "Turned left" };

/** Rotate one, some or all pages; each page keeps its own pending angle until saved. */
export default function RotateTool() {
  const [angles, setAngles] = useState<Record<number, number>>({});
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [anchor, setAnchor] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const preview = usePdfPreview(() => {
    setAngles({});
    setSelected(new Set());
    setAnchor(null);
  });
  const { file, total, thumbs, requestThumb, password, setStatus } = preview;
  const tiles = useTileSize();

  const pageNumbers = useMemo(() => Array.from({ length: total }, (_, i) => i + 1), [total]);
  const turned = pageNumbers.filter((n) => angles[n]).length;

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setSelected(new Set());
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  function click(n: number, shift: boolean) {
    const next = new Set(selected);
    if (shift && anchor !== null) {
      const [a, b] = [anchor, n].sort((x, y) => x - y);
      for (let i = a; i <= b; i++) next.add(i);
    } else if (next.has(n)) {
      next.delete(n);
    } else {
      next.add(n);
    }
    setAnchor(n);
    setSelected(next);
  }

  function turn(degrees: number) {
    setAngles((current) => {
      const next = { ...current };
      for (const n of selected) next[n] = (((next[n] ?? 0) + degrees) % 360 + 360) % 360;
      return next;
    });
  }

  async function save() {
    if (!file || !turned) return;
    setBusy(true);
    setStatus({ kind: "info", text: "Saving…" });
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("angles", toAngleSpec(angles, total));
      if (password) form.append("password", password);
      const name = `${file.name.replace(/\.pdf$/i, "")}-rotated.pdf`;
      await download(await fetch("/api/pdf/rotate", { method: "POST", body: form }), name);
      setStatus({ kind: "ok", text: `Saved ${name} (rotated ${turned} of ${total} pages)` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  const none = !selected.size;

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <>
          <div className="toolbar">
            <span className="summary">
              {selected.size ? `${selected.size} of ${total} selected` : "Click pages to select them (Shift-click for a range)"}
              {turned ? ` · ${turned} page${turned === 1 ? "" : "s"} rotated` : ""}
            </span>
            <button className="primary" disabled={busy || !turned} onClick={save}>
              {busy ? "Saving…" : "Save PDF"}
            </button>
          </div>

          <div className={`selection-bar ${styles.bar}`}>
            <TileSizeControl size={tiles.size} onChange={tiles.choose} />
            <button type="button" disabled={none} onClick={() => turn(-90)}>
              Rotate left
            </button>
            <button type="button" disabled={none} onClick={() => turn(90)}>
              Rotate right
            </button>
            <button type="button" disabled={none} onClick={() => turn(180)}>
              Rotate 180
            </button>
            <button type="button" className="link-button" onClick={() => setSelected(new Set(pageNumbers))}>
              Select all
            </button>
            {!none && (
              <button type="button" className="link-button" onClick={() => setSelected(new Set())}>
                Clear selection
              </button>
            )}
            {turned > 0 && (
              <button type="button" className="link-button" onClick={() => setAngles({})}>
                Reset rotations
              </button>
            )}
          </div>

          <ol className="grid" {...tiles.gridProps}>
            {pageNumbers.map((n) => {
              const angle = angles[n] ?? 0;
              const isSelected = selected.has(n);
              // A sideways page is scaled down so it still fits the portrait-shaped tile.
              const transform = angle ? `rotate(${angle}deg)${angle % 180 ? " scale(0.707)" : ""}` : undefined;
              return (
                <li key={n}>
                  <button
                    type="button"
                    className={`page${isSelected ? " selected" : ""}`}
                    aria-pressed={isSelected}
                    aria-label={`Page ${n}${angle ? `, ${LABELS[angle].toLowerCase()}` : ""}`}
                    onClick={(event) => click(n, event.shiftKey)}
                  >
                    <span className={styles.turn} style={{ transform }}>
                      <LazyThumb src={thumbs[n]} onVisible={() => requestThumb(n)} />
                    </span>
                    <span className="number">{n}</span>
                  </button>
                  <span className={styles.angle}>{angle ? LABELS[angle] : " "}</span>
                </li>
              );
            })}
          </ol>
        </>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
