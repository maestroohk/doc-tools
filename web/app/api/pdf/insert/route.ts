import { join } from "node:path";
import { DocToolsError, doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { fileResponse, handleError, isPageSpec, pdfField, problem, stemOf, text } from "@/lib/route";

export const runtime = "nodejs";

/**
 * Insert blank pages or pages from another PDF, or duplicate pages.
 * Form fields: file, password (optional), mode ("blank" | "from" | "duplicate"), and
 *   blank: count, at; from: other (PDF), otherPassword, fromPages (optional), at; duplicate: pages.
 * `at` is the page the new pages follow: 0 = before page 1, or "end".
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const mode = text(form, "mode");
  const password = text(form, "password");
  const at = text(form, "at");

  if (!file) return problem("Choose a PDF file");
  if (mode !== "duplicate" && !/^(\d+|end)$/.test(at)) return problem("Choose where to insert the pages");

  let other: File | null = null;
  let options: string[];
  if (mode === "blank") {
    const count = Number(text(form, "count"));
    if (!Number.isInteger(count) || count < 1 || count > 1000) return problem("Number of blank pages must be between 1 and 1000");
    options = ["--blank", String(count), "--at", at];
  } else if (mode === "from") {
    other = pdfField(form, "other");
    const fromPages = text(form, "fromPages").replace(/\s/g, "");
    const otherPassword = text(form, "otherPassword");
    if (!other) return problem("Choose the PDF to take pages from");
    if (!isPageSpec(fromPages)) return problem("Invalid pages for the other PDF");
    options = ["--at", at, ...(fromPages ? ["--from-pages", fromPages] : []), ...(otherPassword ? ["--from-password", otherPassword] : [])];
  } else if (mode === "duplicate") {
    const pages = text(form, "pages").replace(/\s/g, "");
    if (!pages || !isPageSpec(pages)) return problem("Choose the pages to duplicate");
    options = ["--duplicate", pages];
  } else {
    return problem("Choose what to insert");
  }

  const name = `${stemOf(file)}-inserted.pdf`;
  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, "input.pdf");
      if (other) options.unshift("--from", await saveUpload(dir, other, "other.pdf"));
      const output = join(dir, "output.pdf");
      await doctools(["pdf", "insert", input, ...options, "-o", output, ...(password ? ["-p", password] : [])]);
      return fileResponse(output, name);
    });
  } catch (error) {
    if (error instanceof DocToolsError) {
      // Show the user's file names instead of the temporary ones.
      const names: Record<string, string> = { "input.pdf": file.name, "other.pdf": other?.name ?? "the other PDF" };
      return problem(error.message.replace(/\b(input|other)\.pdf\b/g, (match) => names[match]).replace("pass --password", "enter its password"));
    }
    return handleError(error);
  }
}
