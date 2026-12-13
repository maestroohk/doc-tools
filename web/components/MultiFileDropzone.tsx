"use client";

import { useRef, useState } from "react";

type Props = {
  onFiles: (files: FileList) => void;
  accept?: string;
  /** Show the slim "add more" style once files are loaded. */
  compact?: boolean;
  label?: string;
};

/** Drop target for several files at once. */
export default function MultiFileDropzone({ onFiles, accept = "application/pdf,.pdf", compact, label = "PDFs" }: Props) {
  const [dragging, setDragging] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  return (
    <div
      className={`dropzone${dragging ? " dragging" : ""}${compact ? " compact" : ""}`}
      onClick={() => inputRef.current?.click()}
      onDragOver={(event) => {
        if (!event.dataTransfer.types.includes("Files")) return;
        event.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(event) => {
        if (!event.dataTransfer.files.length) return;
        event.preventDefault();
        setDragging(false);
        onFiles(event.dataTransfer.files);
      }}
    >
      <input
        ref={inputRef}
        type="file"
        accept={accept}
        multiple
        hidden
        onChange={(event) => {
          if (event.target.files?.length) onFiles(event.target.files);
          event.target.value = "";
        }}
      />
      <span>
        {compact ? (
          <>
            <strong>+ Add more {label}</strong> (drop here or click)
          </>
        ) : (
          <>
            <strong>Drop {label} here</strong> or click to choose several
          </>
        )}
      </span>
    </div>
  );
}
