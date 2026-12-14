import { join } from "node:path";
import { saveUpload } from "@/lib/doctools";
import { job } from "@/lib/jobs";

export const runtime = "nodejs";
export const maxDuration = 600;

const FORMATS = new Set(["original", "jpg", "png", "pdf"]);

/** One file per page (images or PDFs), returned as a single .zip. With stream=1, streams progress (see lib/jobs.ts). */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = form.get("file");
  const format = String(form.get("format") ?? "original");
  const pages = String(form.get("pages") ?? "").trim();
  const dpi = Number(form.get("dpi") ?? 300);
  const password = String(form.get("password") ?? "");

  if (!(file instanceof File) || !file.size) return problem("Choose a PDF file");
  if (!FORMATS.has(format)) return problem(`Unknown format '${format}'`);
  if (!Number.isInteger(dpi) || dpi < 36 || dpi > 1200) return problem("DPI must be between 36 and 1200");
  if (pages && !/^\d+(-\d+)?(,\d+(-\d+)?)*$/.test(pages.replace(/\s/g, ""))) return problem("Invalid pages");

  const stem = file.name.replace(/\.pdf$/i, "").replace(/[\\/:*?"<>|]/g, "_") || "document";

  return job(form, request.signal, async ({ dir, run }) => {
    const input = await saveUpload(dir, file, `${stem}.pdf`);
    const output = join(dir, "output.zip");
    const args =
      format === "pdf"
        ? ["pdf", "split", input, ...(pages ? ["--ranges", pagesAsParts(pages)] : []), "--zip", "-o", output]
        : ["pdf", "images", input, "--format", format, "--dpi", String(dpi), ...(pages ? ["--pages", pages] : []), "--zip", "-o", output];
    if (password) args.push(`--password=${password}`);
    await run(args);
    return { file: output, name: `${stem}-scans.zip` };
  });
}

/** "1-3,5" → "1;2;3;5": one PDF per selected page. */
function pagesAsParts(spec: string): string {
  const parts: number[] = [];
  for (const part of spec.replace(/\s/g, "").split(",").filter(Boolean)) {
    const [a, b] = part.split("-");
    const start = Number(a || 1);
    const end = part.includes("-") ? Number(b || start) : start;
    for (let n = start; n <= end; n++) parts.push(n);
  }
  return parts.join(";");
}

function problem(message: string) {
  return Response.json({ error: message }, { status: 400 });
}
