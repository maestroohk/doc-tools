"use client";

import { useState } from "react";
import SortablePages, { type PageTile } from "@/components/SortablePages";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import { download, usePdfPreview } from "@/lib/usePdfPreview";

/** [3,1,2,5,6,7] with 7 pages -> "3,1-2,5-": ascending runs collapse, a run to the last page stays open. */
function toOrderSpec(order: number[], total: number): string {
  const parts: string[] = [];
  for (let i = 0; i < order.length; i++) {
    const start = order[i];
    while (order[i + 1] === order[i] + 1) i++;
    const end = order[i];
    parts.push(start === end ? `${start}` : end === total ? `${start}-` : `${start}-${end}`);
  }
  return parts.join(",");
}

const range = (total: number) => Array.from({ length: total }, (_, i) => i + 1);

/** Put the pages of one PDF in a new order; pages can also be left out. */
export default function ReorderTool() {
  const [order, setOrder] = useState<number[]>([]);
  const [busy, setBusy] = useState(false);
  const preview = usePdfPreview((count) => setOrder(range(count)));
  const { file, total, thumbs, requestThumb, password, setStatus } = preview;

  const unchanged = order.length === total && order.every((n, i) => n === i + 1);
  const removed = total - order.length;

  const tiles: PageTile[] = order.map((n) => ({
    key: String(n),
    thumb: thumbs[n],
    caption: `p ${n}`,
    title: `Page ${n}`,
    request: () => requestThumb(n),
  }));

  async function save() {
    if (!file || !order.length) return;
    setBusy(true);
    setStatus({ kind: "info", text: "Saving…" });
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("order", toOrderSpec(order, total));
      if (password) form.append("password", password);
      const name = `${file.name.replace(/\.pdf$/i, "")}-reordered.pdf`;
      await download(await fetch("/api/pdf/reorder", { method: "POST", body: form }), name);
      setStatus({ kind: "ok", text: `Saved ${name} (${order.length} page${order.length === 1 ? "" : "s"})` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <>
          <div className="toolbar">
            <span className="summary">
              {unchanged
                ? `${total} pages in their original order`
                : `${order.length} of ${total} pages in a new order${removed ? ` · ${removed} left out` : ""}`}
            </span>
            <button type="button" className="link-button" disabled={!order.length} onClick={() => setOrder([...order].reverse())}>
              Reverse order
            </button>
            <button type="button" className="link-button" disabled={unchanged} onClick={() => setOrder(range(total))}>
              Reset
            </button>
            <button className="primary" disabled={busy || !order.length} onClick={save}>
              {busy ? "Saving…" : "Save PDF"}
            </button>
          </div>

          <SortablePages
            tiles={tiles}
            onReorder={(keys) => setOrder(keys.map(Number))}
            onRemove={(keys) => {
              const gone = new Set(keys.map(Number));
              setOrder((current) => current.filter((n) => !gone.has(n)));
            }}
          />
        </>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
