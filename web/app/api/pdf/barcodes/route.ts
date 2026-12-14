import { join } from "node:path";
import { saveUpload } from "@/lib/doctools";
import { job } from "@/lib/jobs";
import { isPageSpec, pdfField, problem, stemOf, text } from "@/lib/route";

export const runtime = "nodejs";
export const maxDuration = 600;

type FoundCode = { page: number; format: string; text: string; x: number; y: number; w: number; h: number };

/**
 * Every barcode / QR code in the PDF. Returns { codes: [...] } as JSON, or a CSV download when
 * the form field `format` is "csv". With stream=1, streams progress instead (see lib/jobs.ts).
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const pages = text(form, "pages");
  const formats = text(form, "formats");
  const format = text(form, "format") || "json";
  const password = text(form, "password");

  if (!file) return problem("Choose a PDF file");
  if (!isPageSpec(pages)) return problem("Invalid pages");
  if (formats && !/^[a-z0-9 _-]+(,[a-z0-9 _-]+)*$/i.test(formats)) return problem("Invalid barcode types");
  if (format !== "json" && format !== "csv") return problem(`Unknown format '${format}'`);

  return job(form, request.signal, async ({ dir, run }) => {
    const input = await saveUpload(dir, file, "input.pdf");
    const args = ["pdf", "barcodes", input];
    if (pages) args.push("--pages", pages);
    if (formats) args.push("--formats", formats);
    if (password) args.push(`--password=${password}`);
    if (format === "csv") {
      const output = join(dir, "codes.csv");
      await run([...args, "--csv", "-o", output]);
      return { file: output, name: `${stemOf(file)}-codes.csv` };
    }
    const codes = JSON.parse(await run([...args, "--json"])) as FoundCode[];
    return { data: { codes } };
  });
}
