import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { handleError, isPageSpec, pdfField, problem, text } from "@/lib/route";

export const runtime = "nodejs";
export const maxDuration = 300;

/** The PDF's text as plain text or Markdown: JSON { text, pages, pagesWithText }. */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const password = text(form, "password");
  const format = text(form, "format") || "txt";
  const layout = form.get("layout") === "true";
  const pages = text(form, "pages");

  if (!file) return problem("Choose a PDF file");
  if (format !== "txt" && format !== "md") return problem(`Unknown format '${format}'`);
  if (layout && format !== "txt") return problem("Layout applies to plain text only");
  if (!isPageSpec(pages)) return problem("Invalid pages");

  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const output = join(dir, `output.${format}`);
      const args = ["pdf", "to-text", input, "--format", format, "-o", output];
      if (layout) args.push("--layout");
      if (pages) args.push("--pages", pages.replace(/\s/g, ""));
      if (password) args.push("-p", password);
      const stdout = await doctools(args);
      const match = /\((\d+) of (\d+) pages had text\)/.exec(stdout);
      return Response.json({
        text: await readFile(output, "utf-8"),
        pagesWithText: match ? Number(match[1]) : null,
        pages: match ? Number(match[2]) : null,
      });
    });
  } catch (error) {
    return handleError(error);
  }
}
