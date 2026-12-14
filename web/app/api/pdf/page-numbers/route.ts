import { join } from "node:path";
import { doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { fileResponse, handleError, isPageSpec, pdfField, problem, stemOf, text } from "@/lib/route";

export const runtime = "nodejs";

const POSITIONS = new Set(["bottom-center", "bottom-right", "bottom-left", "top-center", "top-right", "top-left"]);

/**
 * Add page numbers.
 * Fields: file, format (with {n}/{total}) or bates (prefix) + digits, position, start, skipFirst ("true"),
 * size, pages, password.
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const format = text(form, "format") || "Page {n} of {total}";
  const bates = form.has("bates") ? text(form, "bates") : null;
  const digits = Number(text(form, "digits") || 6);
  const position = text(form, "position") || "bottom-center";
  const start = Number(text(form, "start") || 1);
  const size = Number(text(form, "size") || 10);
  const pages = text(form, "pages");
  const password = String(form.get("password") ?? "");

  if (!file) return problem("Choose a PDF file");
  if (bates === null && !format.includes("{n}")) return problem("The format needs {n} where the number goes");
  if (format.length > 200 || (bates?.length ?? 0) > 50) return problem("That text is too long");
  if (bates !== null && !/^[A-Za-z0-9_.\-]*$/.test(bates)) return problem("Use letters, digits, - _ or . in the Bates prefix");
  if (!Number.isInteger(digits) || digits < 1 || digits > 12) return problem("Digits must be between 1 and 12");
  if (!POSITIONS.has(position)) return problem("Invalid position");
  if (!Number.isInteger(start) || start < 0 || start > 1e9) return problem("Start must be a whole number");
  if (!(size >= 4 && size <= 72)) return problem("Font size must be between 4 and 72");
  if (!isPageSpec(pages)) return problem("Invalid pages");

  const stem = stemOf(file);
  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const output = join(dir, "output.pdf");
      const args = ["pdf", "number", input, "-o", output, "--position", position, "--start", String(start), "--size", String(size)];
      if (bates !== null) args.push(`--bates=${bates}`, "--digits", String(digits));
      else args.push(`--format=${format}`);
      if (form.get("skipFirst") === "true") args.push("--skip-first");
      if (pages) args.push("--pages", pages.replace(/\s/g, ""));
      if (password) args.push("-p", password);
      await doctools(args);
      return fileResponse(output, `${stem}-numbered.pdf`);
    });
  } catch (error) {
    return handleError(error);
  }
}
