import { join } from "node:path";
import { doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { fileResponse, handleError, pdfField, problem, stemOf, text } from "@/lib/route";

export const runtime = "nodejs";
export const maxDuration = 600;

const PRESETS = new Set(["email", "screen", "print"]);

/**
 * Shrink a PDF. Form fields: file, preset (email | screen | print), dpi and quality (optional overrides),
 * grayscale ("true"), password (optional). The summary ("1.2 MB -> 300 KB, 75% smaller") is in X-Doctools-Summary.
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const preset = text(form, "preset") || "screen";
  const dpiText = text(form, "dpi");
  const qualityText = text(form, "quality");
  const dpi = Number(dpiText);
  const quality = Number(qualityText);
  const grayscale = text(form, "grayscale") === "true";
  const password = text(form, "password");

  if (!file) return problem("Choose a PDF file");
  if (!PRESETS.has(preset)) return problem(`Unknown preset '${preset}'`);
  if (dpiText && (!Number.isInteger(dpi) || dpi < 36 || dpi > 1200)) return problem("DPI must be between 36 and 1200");
  if (qualityText && (!Number.isInteger(quality) || quality < 1 || quality > 95)) return problem("Quality must be between 1 and 95");

  const stem = stemOf(file);
  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const output = join(dir, "output.pdf");
      const args = ["pdf", "compress", input, "--preset", preset, "-o", output];
      if (dpiText) args.push("--dpi", String(dpi));
      if (qualityText) args.push("--quality", String(quality));
      if (grayscale) args.push("--grayscale");
      if (password) args.push("-p", password);
      const stdout = await doctools(args);
      const summary = /\(([^)]*)\)\s*$/.exec(stdout.trim())?.[1] ?? "";
      return fileResponse(output, `${stem}-small.pdf`, { "X-Doctools-Summary": summary });
    });
  } catch (error) {
    return handleError(error);
  }
}
