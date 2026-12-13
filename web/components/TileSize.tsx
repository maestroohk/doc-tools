"use client";

import { useEffect, useState, type CSSProperties } from "react";

export type TileSize = "s" | "m" | "l";

const WIDTHS: Record<TileSize, number> = { s: 96, m: 160, l: 240 };
const KEY = "doctools.tileSize";

/** Remembered thumbnail size; returns props to spread on a page grid. */
export function useTileSize() {
  const [size, setSize] = useState<TileSize>("m");

  useEffect(() => {
    const saved = localStorage.getItem(KEY);
    if (saved === "s" || saved === "m" || saved === "l") setSize(saved);
  }, []);

  function choose(next: TileSize) {
    setSize(next);
    localStorage.setItem(KEY, next);
  }

  const gridProps = { "data-size": size, style: { "--tile": `${WIDTHS[size]}px` } as CSSProperties };
  return { size, choose, gridProps };
}

/** Small S / M / L switch for page thumbnail size. */
export function TileSizeControl({ size, onChange }: { size: TileSize; onChange: (size: TileSize) => void }) {
  return (
    <div className="segmented small" role="radiogroup" aria-label="Thumbnail size">
      {(["s", "m", "l"] as const).map((value) => (
        <button
          key={value}
          type="button"
          role="radio"
          aria-checked={size === value}
          className={size === value ? "active" : ""}
          title={{ s: "Small thumbnails", m: "Medium thumbnails", l: "Large thumbnails" }[value]}
          onClick={() => onChange(value)}
        >
          {value.toUpperCase()}
        </button>
      ))}
    </div>
  );
}
