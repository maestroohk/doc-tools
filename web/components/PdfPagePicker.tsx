"use client";

import { useEffect, useMemo, useState } from "react";
import { fromSpec, toSpec } from "@/lib/pages";
import { download, usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import LazyThumb from "@/components/LazyThumb";
import { TileSizeControl, useTileSize } from "@/components/TileSize";

type Mode = "remove" | "keep";

export default function PdfPagePicker() {
  const [mode, setMode] = useState<Mode>("remove");
  const [marked, setMarked] = useState<Set<number>>(new Set());
  const [specText, setSpecText] = useState("");
  const [lastClicked, setLastClicked] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const preview = usePdfPreview(() => {
    setMarked(new Set());
    setSpecText("");
    setLastClicked(null);
  });
  const { file, total, thumbs, requestThumb, password, setStatus } = preview;
  const tiles = useTileSize();

  const resultCount = mode === "remove" ? total - marked.size : marked.size;

  function updateMarked(next: Set<number>) {
    setMarked(next);
    setSpecText(toSpec(next));
  }

  function toggle(number: number, extend: boolean) {
    const next = new Set(marked);
    if (extend && lastClicked !== null) {
      const [lo, hi] = [Math.min(lastClicked, number), Math.max(lastClicked, number)];
      const value = !marked.has(number);
      for (let n = lo; n <= hi; n++) {
        if (value) next.add(n);
        else next.delete(n);
      }
    } else if (next.has(number)) {
      next.delete(number);
    } else {
      next.add(number);
    }
    setLastClicked(number);
    updateMarked(next);
  }

  async function save() {
    if (!file || !marked.size || resultCount < 1) return;
    setBusy(true);
    setStatus({ kind: "info", text: "Saving…" });
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("mode", mode);
      form.append("pages", toSpec(marked));
      if (password) form.append("password", password);
      const name = `${file.name.replace(/\.pdf$/i, "")}-trimmed.pdf`;
      await download(await fetch("/api/pdf/pages", { method: "POST", body: form }), name);
      setStatus({ kind: "ok", text: `Saved ${name} (${resultCount} of ${total} pages)` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && marked.size) updateMarked(new Set());
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const pageNumbers = useMemo(() => Array.from({ length: total }, (_, i) => i + 1), [total]);

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <>
          <div className="toolbar">
            <div className="segmented" role="radiogroup" aria-label="Action">
              {(["remove", "keep"] as const).map((value) => (
                <button
                  key={value}
                  role="radio"
                  aria-checked={mode === value}
                  className={mode === value ? "active" : ""}
                  onClick={() => setMode(value)}
                >
                  {value === "remove" ? "Remove selected" : "Keep only selected"}
                </button>
              ))}
            </div>
            <label className="spec">
              Pages
              <input
                value={specText}
                placeholder="e.g. 3,5-7"
                onChange={(event) => {
                  setSpecText(event.target.value);
                  setMarked(fromSpec(event.target.value, total));
                }}
              />
            </label>
            <TileSizeControl size={tiles.size} onChange={tiles.choose} />
            <span className="summary">
              {marked.size ? `${resultCount} of ${total} pages will remain` : "Click pages to select them (Shift-click for a range)"}
            </span>
            <button className="primary" disabled={busy || !marked.size || resultCount < 1} onClick={save}>
              {busy ? "Saving…" : "Save PDF"}
            </button>
          </div>

          <ol className={`grid mode-${mode}`} {...tiles.gridProps}>
            {pageNumbers.map((n) => {
              const selected = marked.has(n);
              const dropped = mode === "remove" ? selected : !selected;
              return (
                <li key={n}>
                  <button
                    className={`page${selected ? " selected" : ""}${marked.size && dropped ? " dropped" : ""}`}
                    aria-pressed={selected}
                    aria-label={`Page ${n}`}
                    onClick={(event) => toggle(n, event.shiftKey)}
                  >
                    <LazyThumb src={thumbs[n]} onVisible={() => requestThumb(n)} />
                    <span className="number">{n}</span>
                  </button>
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
