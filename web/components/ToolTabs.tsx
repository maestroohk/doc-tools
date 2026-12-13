"use client";

import { useState } from "react";
import PdfPagePicker from "@/components/PdfPagePicker";
import PdfScanSplitter from "@/components/PdfScanSplitter";

const TOOLS = [
  { id: "pages", label: "Remove or keep pages", blurb: "Remove or keep PDF pages.", Component: PdfPagePicker },
  {
    id: "scans",
    label: "Split into scans",
    blurb: "Turn a scanned PDF into individual scans: one image (or PDF) per page, in a .zip.",
    Component: PdfScanSplitter,
  },
] as const;

export default function ToolTabs() {
  const [active, setActive] = useState<(typeof TOOLS)[number]["id"]>("pages");
  const tool = TOOLS.find((t) => t.id === active)!;

  return (
    <>
      <nav className="tabs" role="tablist" aria-label="Tools">
        {TOOLS.map((t) => (
          <button key={t.id} role="tab" aria-selected={t.id === active} className={t.id === active ? "active" : ""} onClick={() => setActive(t.id)}>
            {t.label}
          </button>
        ))}
      </nav>
      <p className="blurb">{tool.blurb} Files are processed on this computer and never uploaded anywhere.</p>
      <tool.Component key={tool.id} />
    </>
  );
}
