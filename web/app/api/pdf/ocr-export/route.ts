import { readFile } from "node:fs/promises";
import { existsSync } from "node:fs";
import { join } from "node:path";
import { doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { SUMMARY_HEADER, handleError, isPageSpec, problem, summaryOf, text } from "@/lib/route";

export const runtime = "nodejs";
export const maxDuration = 600;

const FORMATS = new Set(["docx", "md", "txt", "json"]);
const IMAGE_MODES = new Set(["none", "figures", "pages"]);
const IMAGE_EXT = /\.(png|jpe?g|tiff?|bmp|webp|gif)$/i;
const MAX_FILES = 300;
const TYPES: Record<string, string> = {
  docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  md: "text/markdown; charset=utf-8",
  txt: "text/plain; charset=utf-8",
  json: "application/json",
  zip: "application/zip",
};

/**
 * OCR a scanned PDF, or images of pages, into Word, Markdown, plain text or JSON.
 * Form fields: files (one PDF, or one or more images, in page order), format (docx | md | txt | json),
 * lang, pages, images (none | figures | pages), password, forceOcr, pageBreaks (default true),
 * preview ("true": answer with JSON holding the file as base64 plus the recognised text for the preview).
 * Markdown with pictures comes back as a .zip holding the .md and its images.
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const files = form.getAll("files").filter((f): f is File => f instanceof File && f.size > 0);
  const format = text(form, "format") || "docx";
  const lang = text(form, "lang") || "eng";
  const pages = text(form, "pages");
  const images = text(form, "images") || "none";
  const password = String(form.get("password") ?? "");
  const forceOcr = text(form, "forceOcr") === "true";
  const pageBreaks = text(form, "pageBreaks") !== "false";
  const preview = text(form, "preview") === "true";

  if (!files.length) return problem("Choose a PDF or images of pages");
  if (files.length > MAX_FILES) return problem(`At most ${MAX_FILES} images at a time`);
  const pdfs = files.filter((f) => /\.pdf$/i.test(f.name) || f.type === "application/pdf");
  if (pdfs.length && files.length > 1) return problem("Choose one PDF, or one or more images (not both)");
  if (!pdfs.length && files.some((f) => !IMAGE_EXT.test(f.name) && !f.type.startsWith("image/"))) {
    return problem("Only PDFs and images (PNG, JPEG, TIFF, BMP, WebP) can be read");
  }
  if (!FORMATS.has(format)) return problem(`Unknown format '${format}'`);
  if (!IMAGE_MODES.has(images)) return problem(`Unknown images option '${images}'`);
  if (!/^[a-z_]+(\+[a-z_]+)*$/i.test(lang)) return problem("Invalid language");
  if (!isPageSpec(pages)) return problem("Invalid pages");

  const stem = (files[0].name.replace(/\.[^.]+$/, "") || "document").replace(/[\\/:*?"<>|]/g, "_");
  const zipped = format === "md" && images !== "none";
  const extension = zipped ? "zip" : format;
  const name = `${stem}.${extension}`;

  try {
    return await withWorkspace(async (dir) => {
      const inputs: string[] = [];
      for (const [i, file] of files.entries()) {
        const ext = pdfs.length ? ".pdf" : (IMAGE_EXT.exec(file.name)?.[0].toLowerCase() ?? ".png");
        inputs.push(await saveUpload(dir, file, pdfs.length ? "input.pdf" : `image-${i}${ext}`));
      }
      const output = join(dir, `${stem.slice(0, 80) || "document"}.${extension}`);
      const previewPath = join(dir, "preview.json");
      const args = ["pdf", "ocr-export", ...inputs, "-o", output, "--format", format, "--lang", lang, "--images", images];
      if (pages) args.push("--pages", pages.replace(/\s/g, ""));
      if (forceOcr) args.push("--force-ocr");
      if (!pageBreaks) args.push("--no-page-breaks");
      if (password) args.push(`--password=${password}`);
      if (preview && format !== "json") args.push("--preview-json", previewPath);
      const summary = summaryOf(await doctools(args));
      const bytes = await readFile(output);

      if (format === "json") {
        return new Response(new Uint8Array(bytes), {
          headers: { "Content-Type": TYPES.json, [SUMMARY_HEADER]: encodeURIComponent(summary) },
        });
      }
      if (preview) {
        const recognised = existsSync(previewPath) ? JSON.parse(await readFile(previewPath, "utf-8")) : null;
        return Response.json(
          { name, type: TYPES[extension], summary, data: bytes.toString("base64"), preview: recognised },
          { headers: { [SUMMARY_HEADER]: encodeURIComponent(summary) } },
        );
      }
      return new Response(new Uint8Array(bytes), {
        headers: {
          "Content-Type": TYPES[extension],
          "Content-Disposition": `attachment; filename*=UTF-8''${encodeURIComponent(name)}`,
          [SUMMARY_HEADER]: encodeURIComponent(summary),
        },
      });
    });
  } catch (error) {
    if (error instanceof Error) {
      // Show the user's file names instead of the temporary ones.
      error.message = error.message
        .replace(/image-(\d+)\.[a-z0-9]+/gi, (_, i) => files[Number(i)]?.name ?? "image")
        .replace(/input\.pdf/g, files[0].name);
    }
    return handleError(error);
  }
}
