"use client";

import type { ComponentType } from "react";
import PdfMerge from "@/components/PdfMerge";
import PdfOcr from "@/components/PdfOcr";
import PdfPagePicker from "@/components/PdfPagePicker";
import PdfScanSplitter from "@/components/PdfScanSplitter";
import ReorderTool from "@/components/tools/reorder";
import RotateTool from "@/components/tools/rotate";
import SplitTool from "@/components/tools/split";
import InsertTool from "@/components/tools/insert";
import ImagesToPdfTool from "@/components/tools/images-to-pdf";
import RemoveBlankTool from "@/components/tools/remove-blank";
import CompressTool from "@/components/tools/compress";
import CleanScanTool from "@/components/tools/clean-scan";
import SplitSpreadsTool from "@/components/tools/split-spreads";
import BarcodesTool from "@/components/tools/barcodes";
import SplitStackTool from "@/components/tools/split-stack";
import WatermarkTool from "@/components/tools/watermark";
import RemoveWatermarkTool from "@/components/tools/remove-watermark";
import PageNumbersTool from "@/components/tools/page-numbers";
import ResizeTool from "@/components/tools/resize";
import CropTool from "@/components/tools/crop";
import ToTextTool from "@/components/tools/to-text";
import TablesTool from "@/components/tools/tables";
import PdfaTool from "@/components/tools/pdfa";
import PasswordTool from "@/components/tools/password";
import PermissionsTool from "@/components/tools/permissions";
import CleanMetadataTool from "@/components/tools/clean-metadata";
import InfoTool from "@/components/tools/info";
import ExtractTool from "@/components/tools/extract";
import BookmarksTool from "@/components/tools/bookmarks";
import PhoneScansTool from "@/components/tools/phone-scans";

import FillSignTool from "@/components/tools/fill-sign";
import FillFormTool from "@/components/tools/fill-form";
import FlattenTool from "@/components/tools/flatten";
import CompareTool from "@/components/tools/compare";
import RedactTool from "@/components/tools/redact";
import ScanToWordTool from "@/components/tools/scan-to-word";
import PdfToWordTool from "@/components/tools/pdf-to-word";

/**
 * Tool slug (from lib/tools.ts) → its screen. Planned tools already point at their file in
 * components/tools/<slug>.tsx, so building a tool means editing only that file (and its route).
 */
const VIEWS: Record<string, ComponentType> = {
  merge: PdfMerge,
  "remove-pages": PdfPagePicker,
  "split-scans": PdfScanSplitter,
  ocr: PdfOcr,
  "scan-to-word": ScanToWordTool,
  "pdf-to-word": PdfToWordTool,
  "reorder": ReorderTool,
  "rotate": RotateTool,
  "split": SplitTool,
  "insert": InsertTool,
  "images-to-pdf": ImagesToPdfTool,
  "remove-blank": RemoveBlankTool,
  "compress": CompressTool,
  "clean-scan": CleanScanTool,
  "split-spreads": SplitSpreadsTool,
  "barcodes": BarcodesTool,
  "split-stack": SplitStackTool,
  "watermark": WatermarkTool,
  "remove-watermark": RemoveWatermarkTool,
  "page-numbers": PageNumbersTool,
  "resize": ResizeTool,
  "crop": CropTool,
  "to-text": ToTextTool,
  "tables": TablesTool,
  "pdfa": PdfaTool,
  "password": PasswordTool,
  "permissions": PermissionsTool,
  "clean-metadata": CleanMetadataTool,
  "info": InfoTool,
  "extract": ExtractTool,
  "bookmarks": BookmarksTool,
  "phone-scans": PhoneScansTool,
  "fill-sign": FillSignTool,
  "fill-form": FillFormTool,
  "flatten": FlattenTool,
  "compare": CompareTool,
  "redact": RedactTool,
};

export default function ToolView({ slug }: { slug: string }) {
  const View = VIEWS[slug];
  return View ? <View /> : <p className="status error">This tool has no screen yet.</p>;
}
