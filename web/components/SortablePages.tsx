"use client";

import { useEffect, useState } from "react";
import LazyThumb from "@/components/LazyThumb";
import { TileSizeControl, useTileSize } from "@/components/TileSize";

export type PageTile = {
  key: string;
  thumb?: string;
  /** Short caption under the thumbnail, e.g. "contract · p3". */
  caption: string;
  title?: string;
  /** Called when the tile scrolls into view and has no thumbnail yet. */
  request?: () => void;
};

type Props = {
  tiles: PageTile[];
  onReorder: (keys: string[]) => void;
  onRemove?: (keys: string[]) => void;
};

/**
 * Page thumbnails that can be put in order, built for long documents:
 * drag one page (or a whole selection), or select pages and move them to the start, the end
 * or any position without dragging. Thumbnails load as they scroll into view.
 */
export default function SortablePages({ tiles, onReorder, onRemove }: Props) {
  const { size, choose, gridProps } = useTileSize();
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [anchor, setAnchor] = useState<string | null>(null);
  const [dragKey, setDragKey] = useState<string | null>(null);
  const [overKey, setOverKey] = useState<string | null>(null);
  const [position, setPosition] = useState("");

  const keys = tiles.map((t) => t.key);
  const chosen = keys.filter((k) => selected.has(k));

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setSelected(new Set());
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  /** Put `moving` (in their current order) at `index` of the list without them. */
  function place(moving: string[], index: number) {
    const set = new Set(moving);
    const rest = keys.filter((k) => !set.has(k));
    rest.splice(Math.max(0, Math.min(rest.length, index)), 0, ...moving);
    onReorder(rest);
  }

  function dropOn(target: string) {
    if (!dragKey) return;
    const moving = selected.has(dragKey) ? chosen : [dragKey];
    if (moving.includes(target)) return;
    const rest = keys.filter((k) => !moving.includes(k));
    const forward = keys.indexOf(moving[0]) < keys.indexOf(target);
    place(moving, rest.indexOf(target) + (forward ? 1 : 0));
  }

  function click(key: string, shift: boolean) {
    const next = new Set(selected);
    if (shift && anchor && keys.includes(anchor)) {
      const [a, b] = [keys.indexOf(anchor), keys.indexOf(key)].sort((x, y) => x - y);
      keys.slice(a, b + 1).forEach((k) => next.add(k));
    } else if (next.has(key)) {
      next.delete(key);
    } else {
      next.add(key);
    }
    setAnchor(key);
    setSelected(next);
  }

  function moveSelected(where: "start" | "end" | "position") {
    if (!chosen.length) return;
    if (where === "start") place(chosen, 0);
    else if (where === "end") place(chosen, keys.length);
    else {
      const n = Number(position);
      if (Number.isInteger(n) && n >= 1) place(chosen, n - 1);
    }
  }

  return (
    <>
      <div className="selection-bar">
        <TileSizeControl size={size} onChange={choose} />
        {chosen.length ? (
          <>
            <span className="count">{chosen.length} selected</span>
            <button type="button" onClick={() => moveSelected("start")}>
              Move to start
            </button>
            <button type="button" onClick={() => moveSelected("end")}>
              Move to end
            </button>
            <form
              className="position-form"
              onSubmit={(event) => {
                event.preventDefault();
                moveSelected("position");
              }}
            >
              <label htmlFor="move-position">Move to position</label>
              <input
                id="move-position"
                type="number"
                min={1}
                max={keys.length}
                value={position}
                onChange={(event) => setPosition(event.target.value)}
                placeholder={`1–${keys.length}`}
              />
              <button type="submit" disabled={!position}>
                Move
              </button>
            </form>
            {onRemove && (
              <button
                type="button"
                className="danger"
                onClick={() => {
                  onRemove(chosen);
                  setSelected(new Set());
                }}
              >
                Remove
              </button>
            )}
            <button type="button" className="link-button" onClick={() => setSelected(new Set())}>
              Clear selection
            </button>
          </>
        ) : (
          <span className="hint">Drag to reorder. Click pages to select several (Shift-click for a range), then move or remove them together.</span>
        )}
      </div>

      <ol className="grid sortable" {...gridProps}>
        {tiles.map((tile, index) => {
          const isSelected = selected.has(tile.key);
          const isMoving = dragKey !== null && (dragKey === tile.key || (selected.has(dragKey) && isSelected));
          return (
            <li
              key={tile.key}
              className={`${isMoving ? "dragging" : ""}${overKey === tile.key && !isMoving ? " drop-target" : ""}`}
              draggable
              onDragStart={(event) => {
                setDragKey(tile.key);
                event.dataTransfer.effectAllowed = "move";
                event.dataTransfer.setData("text/plain", tile.key);
              }}
              onDragEnd={() => {
                setDragKey(null);
                setOverKey(null);
              }}
              onDragOver={(event) => {
                if (!dragKey) return;
                event.preventDefault();
                setOverKey(tile.key);
              }}
              onDrop={(event) => {
                if (!dragKey) return;
                event.preventDefault();
                dropOn(tile.key);
                setDragKey(null);
                setOverKey(null);
              }}
            >
              <button
                type="button"
                className={`page tile${isSelected ? " selected" : ""}`}
                title={tile.title}
                aria-pressed={isSelected}
                aria-label={`${tile.title ?? tile.caption}, position ${index + 1}`}
                onClick={(event) => click(tile.key, event.shiftKey)}
              >
                <LazyThumb src={tile.thumb} onVisible={() => tile.request?.()} />
                <span className="number">{index + 1}</span>
              </button>
              <span className="caption" title={tile.title}>
                {tile.caption}
              </span>
              <span className="tile-actions">
                <button type="button" aria-label={`Move ${tile.caption} earlier`} disabled={index === 0} onClick={() => place([tile.key], index - 1)}>
                  ◀
                </button>
                {onRemove && (
                  <button type="button" aria-label={`Remove ${tile.caption}`} onClick={() => onRemove([tile.key])}>
                    ×
                  </button>
                )}
                <button
                  type="button"
                  aria-label={`Move ${tile.caption} later`}
                  disabled={index === tiles.length - 1}
                  onClick={() => place([tile.key], index + 1)}
                >
                  ▶
                </button>
              </span>
            </li>
          );
        })}
      </ol>
    </>
  );
}
