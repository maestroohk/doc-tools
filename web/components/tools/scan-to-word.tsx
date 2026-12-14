"use client";

import OcrExport from "@/components/OcrExport";

/** Scanned pages or photos to an editable Word, Markdown or text file, with a copyable preview. */
export default function ScanToWordTool() {
  return (
    <section className="picker">
      <OcrExport standalone />
    </section>
  );
}
