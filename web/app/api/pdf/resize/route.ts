import { join } from "node:path";
import { doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { fileResponse, handleError, isPageSpec, pdfField, problem, stemOf, text } from "@/lib/route";

export const runtime = "nodejs";

const FITS = new Set(["contain", "cover", "stretch"]);
const ORIENTATIONS = new Set(["auto", "portrait", "landscape"]);

/** Change page size. Fields: file, size (a4, letter, … or WxH with mm/in/pt), fit, orientation, pages, password. */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const size = text(form, "size").toLowerCase();
  const fit = text(form, "fit") || "contain";
  const orientation = text(form, "orientation") || "auto";
  const pages = text(form, "pages");
  const password = String(form.get("password") ?? "");

  if (!file) return problem("Choose a PDF file");
  if (!/^(a3|a4|a5|letter|legal|\d+(\.\d+)?x\d+(\.\d+)?(mm|in|pt))$/.test(size)) return problem("Invalid page size");
  if (!FITS.has(fit)) return problem("Invalid fit");
  if (!ORIENTATIONS.has(orientation)) return problem("Invalid orientation");
  if (!isPageSpec(pages)) return problem("Invalid pages");

  const stem = stemOf(file);
  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const output = join(dir, "output.pdf");
      const args = ["pdf", "resize", input, "-o", output, "--size", size, "--fit", fit, "--orientation", orientation];
      if (pages) args.push("--pages", pages.replace(/\s/g, ""));
      if (password) args.push("-p", password);
      await doctools(args);
      return fileResponse(output, `${stem}-resized.pdf`);
    });
  } catch (error) {
    return handleError(error);
  }
}
