import { join } from "node:path";
import { DocToolsError, doctools, saveUpload } from "@/lib/doctools";
import { job } from "@/lib/jobs";
import { summaryOf } from "@/lib/route";

export const runtime = "nodejs";
export const maxDuration = 600;

/** Installed OCR languages, or why OCR is unavailable. */
export async function GET() {
  try {
    const languages = JSON.parse(await doctools(["pdf", "ocr-langs", "--json"])) as string[];
    return Response.json({ available: true, languages });
  } catch (error) {
    if (error instanceof DocToolsError) return Response.json({ available: false, error: error.message, languages: [] });
    throw error;
  }
}

/**
 * Returns the PDF with an invisible text layer added to its scanned pages.
 * With stream=1, streams progress instead and leaves the PDF at /api/jobs/<id> (see lib/jobs.ts).
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = form.get("file");
  const lang = String(form.get("lang") ?? "eng");
  const pages = String(form.get("pages") ?? "").trim();
  const redo = form.get("redo") === "true";
  const password = String(form.get("password") ?? "");

  if (!(file instanceof File) || !file.size) return problem("Choose a PDF file");
  if (!/^[a-z_]+(\+[a-z_]+)*$/i.test(lang)) return problem("Invalid language");
  if (pages && !/^\d+(-\d+)?(,\d+(-\d+)?)*$/.test(pages.replace(/\s/g, ""))) return problem("Invalid pages");

  const stem = file.name.replace(/\.pdf$/i, "");
  return job(form, request.signal, async ({ dir, run }) => {
    const input = await saveUpload(dir, file, "input.pdf");
    const output = join(dir, "output.pdf");
    const args = ["pdf", "ocr", input, "--lang", lang, "-o", output];
    if (pages) args.push("--pages", pages);
    if (redo) args.push("--redo");
    if (password) args.push(`--password=${password}`);
    const stdout = await run(args);
    return { file: output, name: `${stem}-searchable.pdf`, summary: summaryOf(stdout) };
  });
}

function problem(message: string) {
  return Response.json({ error: message }, { status: 400 });
}
