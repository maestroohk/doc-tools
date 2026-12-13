"use client";

import { useRef, useState } from "react";
import type { PdfPreview } from "@/lib/usePdfPreview";

/** Drop target, password prompt and status line shared by the PDF tools. */
export function PdfDropzone({ preview }: { preview: PdfPreview }) {
  const { file, total, choose, needsPassword, password, setPassword, open } = preview;
  const [dragging, setDragging] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  return (
    <>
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
    </>
  );
}

export function StatusLine({ preview }: { preview: PdfPreview }) {
  const { status } = preview;
  if (!status) return null;
  return (
    <p className={`status ${status.kind}`} role={status.kind === "error" ? "alert" : "status"}>
      {status.text}
    </p>
  );
}
