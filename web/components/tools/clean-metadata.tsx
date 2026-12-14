"use client";

import { useEffect, useState } from "react";
import { download, usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import styles from "./clean-metadata.module.css";

type Scan = {
  metadata: Record<string, string>;
  xmp: { present: boolean; bytes: number };
  attachments: { name: string; size: number; where: string }[];
  javascript: string[];
  thumbnails: number;
  annotations: Record<string, number>;
  links: number;
  form_fields: number;
  incremental_updates: number;
};

type Item = { key: string; label: string; details: string[] };

const SAFE = new Set(["metadata", "xmp", "attachments", "javascript", "thumbnails"]);
const ALL = [...SAFE, "annotations", "links", "forms"];
const SUMMARY_HEADER = "X-Doctools-Summary";

function size(bytes: number): string {
  if (bytes < 1024) return `${bytes} bytes`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** The categories present in the file, with what was found in each. */
function itemsOf(scan: Scan): Item[] {
  const items: Item[] = [];
  const meta = Object.entries(scan.metadata);
  if (meta.length) items.push({ key: "metadata", label: "Document info", details: meta.map(([k, v]) => `${k}: ${v}`) });
  if (scan.xmp.present) items.push({ key: "xmp", label: "XMP metadata", details: [`${size(scan.xmp.bytes)} of embedded metadata`] });
  if (scan.attachments.length)
    items.push({
      key: "attachments",
      label: plural(scan.attachments.length, "attached file"),
      details: scan.attachments.map((a) => `${a.name} (${size(a.size)}${a.where === "document" ? "" : `, ${a.where}`})`),
    });
  if (scan.javascript.length) items.push({ key: "javascript", label: "JavaScript", details: scan.javascript });
  if (scan.thumbnails) items.push({ key: "thumbnails", label: "Page thumbnails", details: [plural(scan.thumbnails, "embedded preview image")] });
  const notes = Object.entries(scan.annotations);
  if (notes.length)
    items.push({
      key: "annotations",
      label: "Comments and markup",
      details: notes.map(([kind, count]) => `${kind}: ${count}`),
    });
  if (scan.links) items.push({ key: "links", label: "Links", details: [plural(scan.links, "link")] });
  if (scan.form_fields) items.push({ key: "forms", label: "Form fields", details: [plural(scan.form_fields, "field")] });
  return items;
}

/** Scan a PDF for hidden data (author, software, attachments, scripts...) and save a clean copy. */
export default function CleanMetadataTool() {
  const preview = usePdfPreview();
  const { file, total, password, setStatus } = preview;
  const [scan, setScan] = useState<Scan | null>(null);
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  const [removed, setRemoved] = useState<string[] | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setScan(null);
    setRemoved(null);
    if (!file || !total) return;
    let cancelled = false;
    const form = new FormData();
    form.append("file", file);
    form.append("action", "scan");
    if (password) form.append("password", password);
    setStatus({ kind: "info", text: "Looking for hidden data…" });
    fetch("/api/pdf/clean-metadata", { method: "POST", body: form })
      .then(async (response) => {
        const data = await response.json();
        if (!response.ok) throw new Error(data.error ?? response.statusText);
        return data as Scan;
      })
      .then((data) => {
        if (cancelled) return;
        setScan(data);
        setChosen(new Set(itemsOf(data).map((item) => item.key).filter((key) => SAFE.has(key))));
        setStatus(null);
      })
      .catch((error: Error) => !cancelled && setStatus({ kind: "error", text: error.message }));
    return () => {
      cancelled = true;
    };
  }, [file, total]);

  const items = scan ? itemsOf(scan) : [];

  async function strip() {
    if (!file) return;
    let remove = [...chosen];
    if (!remove.length) {
      // Nothing ticked: a fresh copy still drops earlier saved versions. Name a category the file
      // does not contain so nothing else is touched.
      const absent = ALL.find((key) => !items.some((item) => item.key === key));
      if (!scan?.incremental_updates || !absent) return;
      remove = [absent];
    }
    setBusy(true);
    setRemoved(null);
    setStatus({ kind: "info", text: "Removing hidden data…" });
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("action", "strip");
      form.append("remove", remove.join(","));
      if (password) form.append("password", password);
      const response = await fetch("/api/pdf/clean-metadata", { method: "POST", body: form });
      const header = response.headers.get(SUMMARY_HEADER);
      const name = `${file.name.replace(/\.pdf$/i, "")}-clean.pdf`;
      await download(response, name);
      const summary: string[] = header ? JSON.parse(decodeURIComponent(header)) : [];
      setRemoved(summary);
      setStatus({ kind: "ok", text: `Saved ${name}` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  function toggle(key: string, on: boolean) {
    const next = new Set(chosen);
    if (on) next.add(key);
    else next.delete(key);
    setChosen(next);
  }

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {scan && (
        <div className={styles.panel}>
          <h3>{items.length ? "Hidden data found" : "No hidden data found"}</h3>
          {items.length > 0 && (
            <ul className={styles.items}>
              {items.map((item) => (
                <li key={item.key}>
                  <label>
                    <input
                      type="checkbox"
                      checked={chosen.has(item.key)}
                      onChange={(event) => toggle(item.key, event.target.checked)}
                    />
                    {item.label}
                  </label>
                  <ul className={styles.details}>
                    {item.details.map((line, i) => (
                      <li key={i}>{line}</li>
                    ))}
                  </ul>
                </li>
              ))}
            </ul>
          )}
          {scan.incremental_updates > 0 && (
            <p>
              {plural(scan.incremental_updates, "earlier saved version")} of this file{" "}
              {scan.incremental_updates === 1 ? "is" : "are"} still inside it. The clean copy is written from scratch, so{" "}
              {scan.incremental_updates === 1 ? "it is" : "they are"} always removed.
            </p>
          )}
          {(items.length > 0 || scan.incremental_updates > 0) && (
            <div className={styles.row}>
              <button
                className="primary"
                disabled={busy || (!chosen.size && !scan.incremental_updates)}
                onClick={() => void strip()}
              >
                {busy ? "Removing…" : "Remove selected"}
              </button>
            </div>
          )}
        </div>
      )}

      {removed && (
        <div className={styles.panel}>
          <h3>Removed</h3>
          {removed.length ? (
            <ul className={styles.details}>
              {removed.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          ) : (
            <p>Nothing of the chosen kinds was found.</p>
          )}
        </div>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
