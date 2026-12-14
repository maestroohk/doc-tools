import { join } from "node:path";
import { doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { fileResponse, handleError, isPageSpec, pdfField, problem, stemOf, text } from "@/lib/route";

export const runtime = "nodejs";
export const maxDuration = 300;

const KINDS = ["images", "attachments", "links"] as const;

/**
 * Extracts embedded images, attachments and links into one .zip. Counts are sent in the
 * X-Doctools-Counts header (JSON); when nothing is found the response is JSON { counts } instead.
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const password = text(form, "password");
  const pages = text(form, "pages");
  const minSize = Number(text(form, "minSize") || 32);
  const kinds = KINDS.filter((kind) => form.get(kind) === "true");

  if (!file) return problem("Choose a PDF file");
  if (!kinds.length) return problem("Choose at least one thing to extract");
  if (!Number.isInteger(minSize) || minSize < 0 || minSize > 10000) return problem("Minimum size must be 0 to 10000 pixels");
  if (!isPageSpec(pages)) return problem("Invalid pages");

  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const output = join(dir, "extracted.zip");
      const args = ["pdf", "extract", input, ...kinds.map((kind) => `--${kind}`), "--min-size", String(minSize)];
      if (pages) args.push("--pages", pages.replace(/\s/g, ""));
      if (password) args.push("-p", password);
      args.push("--zip", "-o", output, "--json");
      const stdout = await doctools(args);
      const result = JSON.parse(stdout.trim().split(/\r?\n/).pop() ?? "{}");
      const { output: saved, ...counts } = result;
      if (!saved) return Response.json({ counts });
      return fileResponse(output, `${stemOf(file)}-extracted.zip`, { "X-Doctools-Counts": JSON.stringify(counts) });
    });
  } catch (error) {
    return handleError(error);
  }
}
