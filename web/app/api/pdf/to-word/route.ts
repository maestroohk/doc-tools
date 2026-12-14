import { readFile, readdir } from "node:fs/promises";
import { existsSync } from "node:fs";
import { extname, join } from "node:path";
import { saveUpload } from "@/lib/doctools";
import { job } from "@/lib/jobs";
import { isPageSpec, pdfField, problem, stemOf, summaryOf, text } from "@/lib/route";

export const runtime = "nodejs";
export const maxDuration = 600;

const FORMATS = new Set(["docx", "md"]);
const OCR_MODES = new Set(["auto", "always", "never"]);
const TYPES: Record<string, string> = {
  ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  ".md": "text/markdown; charset=utf-8",
  ".zip": "application/zip",
};

/**
 * A PDF to an editable Word document (or Markdown). Form fields: file, password, format (docx | md),
 * pages, images ("false" leaves pictures out), ocr (auto | always | never), lang, pageBreaks (default
 * true), preview ("true": answer with JSON holding the file as base64 plus the converted text and
 * blocks for the preview). Markdown with pictures comes back as a .zip holding the .md and its images.
 * With stream=1, streams progress instead (see lib/jobs.ts).
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const format = text(form, "format") || "docx";
  const pages = text(form, "pages");
  const images = text(form, "images") !== "false";
  const ocr = text(form, "ocr") || "auto";
  const lang = text(form, "lang") || "eng";
  const pageBreaks = text(form, "pageBreaks") !== "false";
  const preview = text(form, "preview") === "true";
  const password = String(form.get("password") ?? "");

  if (!file) return problem("Choose a PDF file");
  if (!FORMATS.has(format)) return problem(`Unknown format '${format}'`);
  if (!OCR_MODES.has(ocr)) return problem(`Unknown OCR option '${ocr}'`);
  if (!/^[a-z_]+(\+[a-z_]+)*$/i.test(lang)) return problem("Invalid language");
  if (!isPageSpec(pages)) return problem("Invalid pages");

  const stem = stemOf(file);
  return job(
    form,
    request.signal,
    async ({ dir, run }) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const outDir = join(dir, "out");
      const output = join(outDir, `${stem.slice(0, 80) || "document"}.${format}`);
      const previewPath = join(dir, "preview.json");
      const args = ["pdf", "to-word", input, "-o", output, "--ocr", ocr, "--lang", lang];
      if (pages) args.push("--pages", pages.replace(/\s/g, ""));
      if (!images) args.push("--no-images");
      if (!pageBreaks) args.push("--no-page-breaks");
      if (format === "md") args.push("--bundle");
      if (preview) args.push("--preview-json", previewPath);
      if (password) args.push(`--password=${password}`);
      const summary = summaryOf(await run(args));

      // Markdown with pictures is written as a .zip of the same name.
      const written = (await readdir(outDir)).map((name) => join(outDir, name));
      const path = written.find((p) => extname(p).toLowerCase() === ".zip") ?? output;
      const extension = extname(path).toLowerCase();
      const name = `${stem}${extension}`;
      if (!preview) return { file: path, name, summary };
      const bytes = await readFile(path);
      const converted = existsSync(previewPath) ? JSON.parse(await readFile(previewPath, "utf-8")) : null;
      return {
        data: { name, type: TYPES[extension], summary, data: bytes.toString("base64"), preview: converted },
      };
    },
    { message: (message) => message.replace(/input\.pdf/g, file.name) },
  );
}
