import { join } from "node:path";
import { saveUpload } from "@/lib/doctools";
import { job } from "@/lib/jobs";
import { isPageSpec, pdfField, problem, stemOf, text, summaryOf } from "@/lib/route";

export const runtime = "nodejs";
export const maxDuration = 600;

const DPIS = new Set(["150", "200", "300", "400", "600"]);
const OPERATIONS = ["deskew", "crop-borders", "despeckle", "bw"] as const;

/**
 * Clean up scanned pages.
 * Form fields: file, password?, pages?, dpi?, deskew / crop-borders / despeckle / bw ("true" or "false"),
 * action: "clean" (returns the PDF) or "preview" with page (returns a before/after JPEG of that page).
 * With stream=1, streams progress instead (see lib/jobs.ts).
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const action = text(form, "action") || "clean";
  const pages = text(form, "pages");
  const dpi = text(form, "dpi") || "300";
  const page = text(form, "page");
  const password = text(form, "password");
  const chosen = Object.fromEntries(OPERATIONS.map((name) => [name, text(form, name) === "true"]));

  if (!file) return problem("Choose a PDF file");
  if (action !== "clean" && action !== "preview") return problem(`Unknown action '${action}'`);
  if (!isPageSpec(pages)) return problem("Invalid pages");
  if (!DPIS.has(dpi)) return problem("Invalid resolution");
  if (action === "preview" && !/^\d{1,5}$/.test(page)) return problem("Choose a page to preview");
  if (action === "clean" && !OPERATIONS.some((name) => chosen[name])) return problem("Choose at least one clean-up step");

  const stem = stemOf(file);
  return job(form, request.signal, async ({ dir, run }) => {
    const input = await saveUpload(dir, file, "input.pdf");
    const output = join(dir, action === "preview" ? "preview.jpg" : "output.pdf");
    const args = ["pdf", "clean", input, "--dpi", dpi, "-o", output];
    for (const name of OPERATIONS) {
      if (name === "deskew" || name === "crop-borders") args.push(chosen[name] ? `--${name}` : `--no-${name}`);
      else if (chosen[name]) args.push(`--${name}`);
    }
    if (action === "preview") args.push("--preview", page);
    else if (pages) args.push("--pages", pages.replace(/\s/g, ""));
    if (password) args.push(`--password=${password}`);
    const stdout = await run(args);
    const name = action === "preview" ? `${stem}-preview-p${page}.jpg` : `${stem}-clean.pdf`;
    return { file: output, name, summary: summaryOf(stdout) };
  });
}
