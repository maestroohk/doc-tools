import { join } from "node:path";
import { doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { SUMMARY_HEADER, fileResponse, handleError, isPageSpec, pdfField, problem, stemOf, text } from "@/lib/route";

export const runtime = "nodejs";

const UNITS = new Set(["mm", "pt", "in"]);
const NUMBER = /^\d+(\.\d+)?$/;

/**
 * Crop pages. Fields: file, mode ("manual" | "auto"), margins ("top,right,bottom,left"),
 * padding, unit, pages, password. The summary header says how many pages were cropped.
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const mode = text(form, "mode") || "manual";
  const margins = text(form, "margins").replace(/\s/g, "");
  const padding = text(form, "padding") || "5";
  const unit = text(form, "unit") || "mm";
  const pages = text(form, "pages");
  const password = String(form.get("password") ?? "");

  if (!file) return problem("Choose a PDF file");
  if (mode !== "manual" && mode !== "auto") return problem("Invalid mode");
  if (mode === "manual" && !margins.split(",").every((v) => NUMBER.test(v))) return problem("Margins must be four numbers");
  if (mode === "manual" && margins.split(",").length !== 4) return problem("Margins must be four numbers");
  if (!NUMBER.test(padding)) return problem("Invalid padding");
  if (!UNITS.has(unit)) return problem("Invalid unit");
  if (!isPageSpec(pages)) return problem("Invalid pages");

  const stem = stemOf(file);
  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const output = join(dir, "output.pdf");
      const args = ["pdf", "crop", input, "-o", output, "--unit", unit];
      if (mode === "auto") args.push("--auto", "--padding", padding);
      else args.push("--margins", margins);
      if (pages) args.push("--pages", pages.replace(/\s/g, ""));
      if (password) args.push("-p", password);
      const stdout = await doctools(args);
      const summary = /\(([^)]*)\)\s*$/.exec(stdout.trim())?.[1] ?? "";
      return fileResponse(output, `${stem}-cropped.pdf`, { [SUMMARY_HEADER]: summary });
    });
  } catch (error) {
    return handleError(error);
  }
}
