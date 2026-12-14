"use client";

import { useEffect, useRef, useState } from "react";
import MultiFileDropzone from "@/components/MultiFileDropzone";
import SortablePages, { type PageTile } from "@/components/SortablePages";
import { download, type Status } from "@/lib/usePdfPreview";

type Picture = { id: string; file: File; url: string };
type PageSize = "fit" | "a4" | "letter";

const PAGE_SIZES: { value: PageSize; label: string; title: string }[] = [
  { value: "fit", label: "Fit to image", title: "Each page is exactly the size of its image" },
  { value: "a4", label: "A4", title: "Images centred on A4 pages, turned to suit each image" },
  { value: "letter", label: "Letter", title: "Images centred on Letter pages, turned to suit each image" },
];

const IMAGE_EXT = /\.(jpe?g|png|gif|bmp|tiff?|webp)$/i;

/** Turn photos and scans into one PDF, one page per image, in the chosen order. */
export default function ImagesToPdfTool() {
  const [pictures, setPictures] = useState<Picture[]>([]);
  const [pageSize, setPageSize] = useState<PageSize>("fit");
  const [margin, setMargin] = useState("");
  const [status, setStatus] = useState<Status>(null);
  const [busy, setBusy] = useState(false);
  const nextId = useRef(0);
  const urls = useRef<string[]>([]);

  // Object URLs are freed when the screen goes away (and when an image is removed).
  useEffect(() => () => urls.current.forEach((url) => URL.revokeObjectURL(url)), []);

  function onFiles(list: FileList) {
    const added: Picture[] = [];
    const skipped: string[] = [];
    for (const file of Array.from(list)) {
      if (!file.type.startsWith("image/") && !IMAGE_EXT.test(file.name)) {
        skipped.push(file.name);
        continue;
      }
      const url = URL.createObjectURL(file);
      urls.current.push(url);
      added.push({ id: `img-${nextId.current++}`, file, url });
    }
    setPictures((current) => [...current, ...added]);
    setStatus(skipped.length ? { kind: "error", text: `Skipped (not images): ${skipped.join(", ")}` } : null);
  }

  function removeKeys(keys: string[]) {
    const gone = new Set(keys);
    setPictures((current) => {
      current.filter((p) => gone.has(p.id)).forEach((p) => URL.revokeObjectURL(p.url));
      return current.filter((p) => !gone.has(p.id));
    });
  }

  function clear() {
    pictures.forEach((p) => URL.revokeObjectURL(p.url));
    setPictures([]);
    setStatus(null);
  }

  async function save() {
    if (!pictures.length) return;
    setBusy(true);
    setStatus({ kind: "info", text: `Creating a PDF from ${pictures.length} image${pictures.length === 1 ? "" : "s"}…` });
    try {
      const stem = pictures[0].file.name.replace(/\.[^.]+$/, "") || "images";
      const form = new FormData();
      pictures.forEach((p, i) => form.append(`image${i}`, p.file));
      form.append("pageSize", pageSize);
      if (margin.trim()) form.append("margin", margin.trim());
      form.append("name", stem);
      const name = `${stem}.pdf`;
      await download(await fetch("/api/pdf/images-to-pdf", { method: "POST", body: form }), name);
      setStatus({ kind: "ok", text: `Saved ${name} (${pictures.length} page${pictures.length === 1 ? "" : "s"})` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  const tiles: PageTile[] = pictures.map((p) => ({ key: p.id, thumb: p.url, caption: p.file.name, title: p.file.name }));
  const marginValue = Number(margin);
  const marginInvalid = margin.trim() !== "" && (!Number.isFinite(marginValue) || marginValue < 0 || marginValue > 100);

  return (
    <section className="picker">
      <MultiFileDropzone onFiles={onFiles} accept="image/*" label="images" compact={pictures.length > 0} />

      {pictures.length > 0 && (
        <>
          <div className="toolbar">
            <div className="segmented" role="radiogroup" aria-label="Page size">
              {PAGE_SIZES.map(({ value, label, title }) => (
                <button
                  key={value}
                  type="button"
                  title={title}
                  role="radio"
                  aria-checked={pageSize === value}
                  className={pageSize === value ? "active" : ""}
                  onClick={() => setPageSize(value)}
                >
                  {label}
                </button>
              ))}
            </div>
            <label className="spec">
              Margin (mm)
              <input
                type="number"
                min={0}
                max={100}
                step={1}
                value={margin}
                placeholder={pageSize === "fit" ? "0" : "10"}
                onChange={(event) => setMargin(event.target.value)}
                aria-invalid={marginInvalid}
              />
            </label>
            <span className="summary">
              {pictures.length} image{pictures.length === 1 ? "" : "s"} · one page each
            </span>
            <button type="button" className="link-button" onClick={clear}>
              Clear all
            </button>
            <button className="primary" disabled={busy || marginInvalid} onClick={save}>
              {busy ? "Working…" : "Create PDF"}
            </button>
          </div>

          <SortablePages
            tiles={tiles}
            onReorder={(keys) => {
              const map = new Map(pictures.map((p) => [p.id, p]));
              setPictures(keys.map((k) => map.get(k)!));
            }}
            onRemove={removeKeys}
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
