"use client";

import type { ComponentType } from "react";
import PdfMerge from "@/components/PdfMerge";
import PdfOcr from "@/components/PdfOcr";
import PdfPagePicker from "@/components/PdfPagePicker";
import PdfScanSplitter from "@/components/PdfScanSplitter";

/** Tool slug (from lib/tools.ts) → its UI. */
const VIEWS: Record<string, ComponentType> = {
  merge: PdfMerge,
  "remove-pages": PdfPagePicker,
  "split-scans": PdfScanSplitter,
  ocr: PdfOcr,
};

export default function ToolView({ slug }: { slug: string }) {
  const View = VIEWS[slug];
  return View ? <View /> : <p className="status error">This tool has no screen yet.</p>;
}
