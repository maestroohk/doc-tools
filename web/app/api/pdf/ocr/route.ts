import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { DocToolsError, doctools, saveUpload, withWorkspace } from "@/lib/doctools";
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

/** Returns the PDF with an invisible text layer added to its scanned pages. */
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

  try {
    const { pdf, summary } = await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const output = join(dir, "output.pdf");
      const args = ["pdf", "ocr", input, "--lang", lang, "-o", output];
      if (pages) args.push("--pages", pages);
      if (redo) args.push("--redo");
      if (password) args.push("-p", password);
      const stdout = await doctools(args);
      return { pdf: await readFile(output), summary: summaryOf(stdout) };
    });

    const stem = file.name.replace(/\.pdf$/i, "");
    return new Response(new Uint8Array(pdf), {
      headers: {
        "Content-Type": "application/pdf",
        "Content-Disposition": `attachment; filename*=UTF-8''${encodeURIComponent(`${stem}-searchable.pdf`)}`,
        "X-Doctools-Summary": encodeURIComponent(summary),
      },
    });
  } catch (error) {
    if (error instanceof DocToolsError) return problem(error.message);
    throw error;
  }
}

function problem(message: string) {
  return Response.json({ error: message }, { status: 400 });
}
