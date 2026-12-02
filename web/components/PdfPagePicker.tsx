"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type { PDFDocumentProxy } from "pdfjs-dist";
import { fromSpec, toSpec } from "@/lib/pages";

type Mode = "remove" | "keep";

const THUMB_WIDTH = 160;

async function loadPdf(bytes: ArrayBuffer, password?: string): Promise<PDFDocumentProxy> {
  const pdfjs = await import("pdfjs-dist");
  pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";
  return pdfjs.getDocument({ data: new Uint8Array(bytes.slice(0)), password }).promise;
}

async function renderThumb(doc: PDFDocumentProxy, number: number): Promise<string> {
  const page = await doc.getPage(number);
  const base = page.getViewport({ scale: 1 });
  const viewport = page.getViewport({ scale: (THUMB_WIDTH * 2) / base.width });
  const canvas = document.createElement("canvas");
  canvas.width = Math.ceil(viewport.width);
  canvas.height = Math.ceil(viewport.height);
  await page.render({ canvas, viewport }).promise;
  page.cleanup();
  return canvas.toDataURL("image/jpeg", 0.8);
}

export default function PdfPagePicker() {
  const [file, setFile] = useState<File | null>(null);
  const [bytes, setBytes] = useState<ArrayBuffer | null>(null);
  const [password, setPassword] = useState("");
  const [needsPassword, setNeedsPassword] = useState(false);
  const [total, setTotal] = useState(0);
  const [thumbs, setThumbs] = useState<Record<number, string>>({});
  const [mode, setMode] = useState<Mode>("remove");
  const [marked, setMarked] = useState<Set<number>>(new Set());
  const [specText, setSpecText] = useState("");
  const [lastClicked, setLastClicked] = useState<number | null>(null);
  const [status, setStatus] = useState<{ kind: "info" | "error" | "ok"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [dragging, setDragging] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const loadId = useRef(0);

  const resultCount = mode === "remove" ? total - marked.size : marked.size;

  async function open(nextFile: File, nextPassword = "") {
    const id = ++loadId.current;
    const buffer = bytes && file === nextFile ? bytes : await nextFile.arrayBuffer();
    setFile(nextFile);
    setBytes(buffer);
    setThumbs({});
    setMarked(new Set());
    setSpecText("");
    setLastClicked(null);
    setTotal(0);
    setStatus({ kind: "info", text: "Reading PDF…" });
    try {
      const doc = await loadPdf(buffer, nextPassword || undefined);
      if (id !== loadId.current) return;
      setNeedsPassword(false);
      setTotal(doc.numPages);
      setStatus(null);
      for (let n = 1; n <= doc.numPages; n++) {
        const url = await renderThumb(doc, n);
        if (id !== loadId.current) return;
        setThumbs((current) => ({ ...current, [n]: url }));
      }
      void doc.loadingTask.destroy();
    } catch (error) {
      if (id !== loadId.current) return;
      if ((error as Error).name === "PasswordException") {
        setNeedsPassword(true);
        setStatus({ kind: nextPassword ? "error" : "info", text: nextPassword ? "Wrong password" : "This PDF needs a password" });
      } else {
        setStatus({ kind: "error", text: `Could not read this PDF: ${(error as Error).message}` });
      }
    }
  }

  function choose(files: FileList | null) {
    const picked = files?.[0];
    if (!picked) return;
    if (!picked.name.toLowerCase().endsWith(".pdf")) {
      setStatus({ kind: "error", text: `${picked.name} is not a PDF` });
      return;
    }
    setPassword("");
    setBytes(null);
    void open(picked);
  }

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
      const response = await fetch("/api/pdf/pages", { method: "POST", body: form });
      if (!response.ok) {
        const { error } = await response.json().catch(() => ({ error: response.statusText }));
        throw new Error(error);
      }
      const name = `${file.name.replace(/\.pdf$/i, "")}-trimmed.pdf`;
      const url = URL.createObjectURL(await response.blob());
      const link = Object.assign(document.createElement("a"), { href: url, download: name });
      link.click();
      URL.revokeObjectURL(url);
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
      <div
        className={`dropzone${dragging ? " dragging" : ""}${file ? " compact" : ""}`}
        onClick={() => inputRef.current?.click()}
        onDragOver={(event) => {
          event.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(event) => {
          event.preventDefault();
          setDragging(false);
          choose(event.dataTransfer.files);
        }}
      >
        <input
          ref={inputRef}
          type="file"
          accept="application/pdf,.pdf"
          hidden
          onChange={(event) => {
            choose(event.target.files);
            event.target.value = "";
          }}
        />
        {file ? (
          <span>
            <strong>{file.name}</strong> {total > 0 && <>· {total} pages</>} · <u>choose another</u>
          </span>
        ) : (
          <span>
            <strong>Drop a PDF here</strong> or click to choose one
          </span>
        )}
      </div>

      {needsPassword && file && (
        <form
          className="password"
          onSubmit={(event) => {
            event.preventDefault();
            void open(file, password);
          }}
        >
          <label htmlFor="pdf-password">Password</label>
          <input id="pdf-password" type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoFocus />
          <button type="submit">Open</button>
        </form>
      )}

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
            <span className="summary">
              {marked.size ? `${resultCount} of ${total} pages will remain` : "Click pages to select them (Shift-click for a range)"}
            </span>
            <button className="primary" disabled={busy || !marked.size || resultCount < 1} onClick={save}>
              {busy ? "Saving…" : "Save PDF"}
            </button>
          </div>

          <ol className={`grid mode-${mode}`}>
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
                    {thumbs[n] ? <img src={thumbs[n]} alt="" width={THUMB_WIDTH} /> : <span className="placeholder" />}
                    <span className="number">{n}</span>
                  </button>
                </li>
              );
            })}
          </ol>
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
