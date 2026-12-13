"use client";

import { useMemo, useState } from "react";
import MultiFileDropzone from "@/components/MultiFileDropzone";
import SortablePages, { type PageTile } from "@/components/SortablePages";
import { download, type Status } from "@/lib/usePdfPreview";
import { usePdfFiles, type PdfFile } from "@/lib/usePdfFiles";

type PageRef = { key: string; fileId: string; page: number };

/** "0:1-3,1:2" — consecutive pages of the same file collapse into one range. */
function toOrder(pages: PageRef[], indexOf: Map<string, number>): string {
  const runs: string[] = [];
  for (let i = 0; i < pages.length; i++) {
    const start = pages[i];
    let end = start;
    while (pages[i + 1] && pages[i + 1].fileId === start.fileId && pages[i + 1].page === end.page + 1) end = pages[++i];
    runs.push(`${indexOf.get(start.fileId)}:${start.page === end.page ? start.page : `${start.page}-${end.page}`}`);
  }
  return runs.join(",");
}

/** Combine several PDFs into one, choosing and ordering the pages. */
export default function PdfMerge() {
  const [pages, setPages] = useState<PageRef[]>([]);
  const [status, setStatus] = useState<Status>(null);
  const [busy, setBusy] = useState(false);
  const { files, add, remove, move, unlock, clear, requestThumb } = usePdfFiles((file) =>
    setPages((current) => [
      ...current.filter((p) => p.fileId !== file.id),
      ...Array.from({ length: file.total }, (_, i) => ({ key: `${file.id}:${i + 1}`, fileId: file.id, page: i + 1 })),
    ]),
  );

  const byId = useMemo(() => new Map(files.map((f) => [f.id, f])), [files]);
  const visible = pages.filter((p) => byId.has(p.fileId));
  const ready = files.filter((f) => f.total > 0);
  const blocked = files.some((f) => f.needsPassword || f.error || !f.total);

  const tiles: PageTile[] = visible.map((p) => {
    const file = byId.get(p.fileId)!;
    return {
      key: p.key,
      thumb: file.thumbs[p.page],
      caption: `${file.stem} · p${p.page}`,
      title: `${file.file.name}, page ${p.page}`,
      request: () => requestThumb(file.id, p.page),
    };
  });

  function onFiles(list: FileList) {
    const skipped = add(list);
    setStatus(skipped.length ? { kind: "error", text: `Skipped (not PDFs): ${skipped.join(", ")}` } : null);
  }

  function removeFile(file: PdfFile) {
    remove(file.id);
    setPages((current) => current.filter((p) => p.fileId !== file.id));
  }

  function moveFile(file: PdfFile, delta: number) {
    const order = files.map((f) => f.id);
    const from = order.indexOf(file.id);
    const to = from + delta;
    if (to < 0 || to >= order.length) return;
    order.splice(to, 0, order.splice(from, 1)[0]);
    move(file.id, delta);
    // Regroup pages to follow the new file order, keeping each file's page order.
    setPages((current) => order.flatMap((id) => current.filter((p) => p.fileId === id)));
  }

  function resetPages() {
    setPages(ready.flatMap((f) => Array.from({ length: f.total }, (_, i) => ({ key: `${f.id}:${i + 1}`, fileId: f.id, page: i + 1 }))));
  }

  async function save() {
    if (!visible.length || blocked) return;
    setBusy(true);
    setStatus({ kind: "info", text: "Merging…" });
    try {
      const used = files.filter((f) => visible.some((p) => p.fileId === f.id));
      const indexOf = new Map(used.map((f, i) => [f.id, i]));
      const form = new FormData();
      used.forEach((f, i) => {
        form.append(`file${i}`, f.file);
        if (f.password) form.append(`password${i}`, f.password);
      });
      form.append("order", toOrder(visible, indexOf));
      const name = `${used[0].file.name.replace(/\.pdf$/i, "")}-merged.pdf`;
      await download(await fetch("/api/pdf/merge", { method: "POST", body: form }), name);
      setStatus({ kind: "ok", text: `Saved ${name} (${visible.length} pages from ${used.length} file${used.length === 1 ? "" : "s"})` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="picker">
      <MultiFileDropzone onFiles={onFiles} compact={files.length > 0} />

      {files.length > 0 && (
        <>
          <ol className="file-list">
            {files.map((file, index) => (
              <li key={file.id}>
                <span className="file-index">{index + 1}</span>
                <span className="file-name" title={file.file.name}>
                  {file.file.name}
                </span>
                <span className="file-meta">
                  {file.error ? (
                    <span className="error-text">{file.error}</span>
                  ) : file.needsPassword ? (
                    "Locked"
                  ) : file.total ? (
                    `${file.total} page${file.total === 1 ? "" : "s"}`
                  ) : (
                    "Reading…"
                  )}
                </span>
                {file.needsPassword && (
                  <form
                    className="inline-password"
                    onSubmit={(event) => {
                      event.preventDefault();
                      unlock(file.id, String(new FormData(event.currentTarget).get("password") ?? ""));
                    }}
                  >
                    <input name="password" type="password" placeholder="Password" aria-label={`Password for ${file.file.name}`} />
                    <button type="submit">Open</button>
                  </form>
                )}
                <span className="file-actions">
                  <button type="button" aria-label={`Move ${file.file.name} up`} disabled={index === 0} onClick={() => moveFile(file, -1)}>
                    ↑
                  </button>
                  <button type="button" aria-label={`Move ${file.file.name} down`} disabled={index === files.length - 1} onClick={() => moveFile(file, 1)}>
                    ↓
                  </button>
                  <button type="button" aria-label={`Remove ${file.file.name}`} onClick={() => removeFile(file)}>
                    ×
                  </button>
                </span>
              </li>
            ))}
          </ol>

          <div className="toolbar">
            <span className="summary">
              {visible.length} page{visible.length === 1 ? "" : "s"} from {ready.length} file{ready.length === 1 ? "" : "s"}
            </span>
            <button type="button" className="link-button" onClick={resetPages}>
              Reset order
            </button>
            <button type="button" className="link-button" onClick={() => { clear(); setPages([]); setStatus(null); }}>
              Clear all
            </button>
            <button className="primary" disabled={busy || !visible.length || blocked} onClick={save}>
              {busy ? "Merging…" : "Merge & download"}
            </button>
          </div>

          <SortablePages
            tiles={tiles}
            onReorder={(keys) => {
              const map = new Map(pages.map((p) => [p.key, p]));
              setPages(keys.map((k) => map.get(k)!));
            }}
            onRemove={(keys) => {
              const gone = new Set(keys);
              setPages((current) => current.filter((p) => !gone.has(p.key)));
            }}
          />
        </>
      )}

      {status && (
        <p className={`status ${status.kind}`} role={status.kind === "error" ? "alert" : "status"}>
          {status.text}
        </p>
      )}
    </section>
  );
}
