"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { download, usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import LazyThumb from "@/components/LazyThumb";
import { TileSizeControl, useTileSize } from "@/components/TileSize";
import styles from "./split-spreads.module.css";

type Gutter = "auto" | "middle";
type Order = "ltr" | "rtl";

// Same name as SUMMARY_HEADER in lib/route.ts (server-only module, so not imported here).
const SUMMARY_HEADER = "X-Doctools-Summary";
const OVERLAPS = [0, 1, 2, 5];

/** Cuts two-page scans of open books into single pages, without re-rendering them. */
export default function SplitSpreadsTool() {
  const [gutter, setGutter] = useState<Gutter>("auto");
  const [order, setOrder] = useState<Order>("ltr");
  const [overlap, setOverlap] = useState(0);
  const [cuts, setCuts] = useState<Record<number, number | null> | null>(null);
  const [busy, setBusy] = useState(false);
  const preview = usePdfPreview(() => setCuts(null));
  const { file, total, thumbs, requestThumb, password, setStatus } = preview;
  const tiles = useTileSize();
  const detectId = useRef(0);

  useEffect(() => {
    if (!file || !total) return;
    const id = ++detectId.current;
    setCuts(null);
    setStatus({ kind: "info", text: gutter === "auto" ? "Finding the fold on each page…" : "Checking page shapes…" });
    const data = new FormData();
    data.append("file", file);
    data.append("action", "detect");
    data.append("gutter", gutter);
    if (password) data.append("password", password);
    fetch("/api/pdf/split-spreads", { method: "POST", body: data })
      .then(async (response) => {
        const body = await response.json().catch(() => ({ error: response.statusText }));
        if (!response.ok) throw new Error(body.error);
        return body as { page: number; cut: number | null }[];
      })
      .then((list) => {
        if (id !== detectId.current) return;
        setCuts(Object.fromEntries(list.map(({ page, cut }) => [page, cut])));
        setStatus(null);
      })
      .catch((error: Error) => {
        if (id === detectId.current) setStatus({ kind: "error", text: error.message });
      });
  }, [file, total, gutter, password]);

  const spreads = useMemo(() => Object.values(cuts ?? {}).filter((cut) => cut !== null).length, [cuts]);

  async function split() {
    if (!file || !spreads) return;
    setBusy(true);
    setStatus({ kind: "info", text: `Splitting ${spreads} spread${spreads === 1 ? "" : "s"}…` });
    try {
      const data = new FormData();
      data.append("file", file);
      data.append("action", "split");
      data.append("gutter", gutter);
      data.append("order", order);
      data.append("overlap", String(overlap));
      if (password) data.append("password", password);
      const response = await fetch("/api/pdf/split-spreads", { method: "POST", body: data });
      const summary = decodeURIComponent(response.headers.get(SUMMARY_HEADER) ?? "");
      const name = `${file.name.replace(/\.pdf$/i, "")}-split.pdf`;
      await download(response, name);
      setStatus({ kind: "ok", text: `Saved ${name}${summary ? ` (${summary})` : ""}` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  const pageNumbers = useMemo(() => Array.from({ length: total }, (_, i) => i + 1), [total]);

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <>
          <div className="toolbar">
            <div className="segmented" role="radiogroup" aria-label="Where to cut">
              {(
                [
                  ["auto", "Find the fold", "Looks for the binding shadow or the gap between the pages"],
                  ["middle", "Cut in the middle", "Always cut each spread exactly in half"],
                ] as const
              ).map(([value, label, title]) => (
                <button
                  key={value}
                  role="radio"
                  title={title}
                  aria-checked={gutter === value}
                  className={gutter === value ? "active" : ""}
                  onClick={() => setGutter(value)}
                >
                  {label}
                </button>
              ))}
            </div>
            <label className="spec">
              Reading order
              <select value={order} onChange={(event) => setOrder(event.target.value as Order)}>
                <option value="ltr">Left page first</option>
                <option value="rtl">Right page first (right-to-left books)</option>
              </select>
            </label>
            <label className="spec" title="Let each half extend past the cut, so nothing near the fold is lost">
              Overlap
              <select value={overlap} onChange={(event) => setOverlap(Number(event.target.value))}>
                {OVERLAPS.map((value) => (
                  <option key={value} value={value}>
                    {value ? `${value}%` : "None"}
                  </option>
                ))}
              </select>
            </label>
            <TileSizeControl size={tiles.size} onChange={tiles.choose} />
            <span className="summary">
              {cuts === null
                ? "Checking pages…"
                : `${spreads} of ${total} pages are spreads · ${total + spreads} pages after splitting`}
            </span>
            <button className="primary" disabled={busy || !spreads} onClick={split}>
              {busy ? "Splitting…" : "Split pages"}
            </button>
          </div>

          <ol className="grid" {...tiles.gridProps}>
            {pageNumbers.map((n) => {
              const cut = cuts?.[n] ?? null;
              const leftFirst = order === "ltr";
              return (
                <li key={n}>
                  <div className={`page ${styles.tile}`} aria-label={`Page ${n}`}>
                    <LazyThumb src={thumbs[n]} onVisible={() => requestThumb(n)} />
                    {cut !== null && (
                      <>
                        <span className={styles.cut} style={{ left: `${cut * 100}%` }} />
                        <span className={styles.half} style={{ left: `${(cut * 100) / 2}%` }}>
                          {leftFirst ? "1" : "2"}
                        </span>
                        <span className={styles.half} style={{ left: `${cut * 100 + ((1 - cut) * 100) / 2}%` }}>
                          {leftFirst ? "2" : "1"}
                        </span>
                      </>
                    )}
                    <span className="number">{n}</span>
                  </div>
                  <span className="caption">
                    {cuts === null ? "" : cut !== null ? `Cut at ${Math.round(cut * 100)}%` : "Single page, kept as is"}
                  </span>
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
