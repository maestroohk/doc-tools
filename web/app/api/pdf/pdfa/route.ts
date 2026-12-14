import { join } from "node:path";
import { DocToolsError, doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { SUMMARY_HEADER, fileResponse, handleError, pdfField, problem, stemOf, text } from "@/lib/route";

export const runtime = "nodejs";
export const maxDuration = 600;

const LEVELS = new Set(["1b", "2b", "3b"]);
const COLORS = new Set(["rgb", "cmyk"]);

/** Whether Ghostscript (the PDF/A engine) is installed. */
export async function GET() {
  try {
    const engine = JSON.parse(await doctools(["pdf", "pdfa-engine", "--json"])) as { version: string };
    return Response.json({ available: true, version: engine.version });
  } catch (error) {
    if (error instanceof DocToolsError) return Response.json({ available: false, error: error.message });
    throw error;
  }
}

/**
 * Convert to PDF/A. Form fields: file, level (1b|2b|3b), color (rgb|cmyk), password (optional).
 * The self-check results come back as JSON in the X-Doctools-Summary header (URI-encoded).
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const level = text(form, "level") || "2b";
  const color = text(form, "color") || "rgb";
  const password = text(form, "password");

  if (!file) return problem("Choose a PDF file");
  if (!LEVELS.has(level)) return problem("Unknown PDF/A level");
  if (!COLORS.has(color)) return problem("Unknown colour model");

  const stem = stemOf(file);
  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const output = join(dir, "output.pdf");
      const args = ["pdf", "pdfa", input, "--level", level, "--color", color, "--json", "-o", output];
      if (password) args.push("-p", password);
      const check = JSON.parse(await doctools(args)) as { items: unknown[]; passed: boolean };
      const summary = JSON.stringify({ passed: check.passed, items: check.items });
      return fileResponse(output, `${stem}-pdfa.pdf`, { [SUMMARY_HEADER]: summary });
    });
  } catch (error) {
    return handleError(error);
  }
}
