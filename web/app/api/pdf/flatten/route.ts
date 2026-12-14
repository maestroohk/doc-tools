import { join } from "node:path";
import { DocToolsError, doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { fileResponse, handleError, isPageSpec, pdfField, problem, stemOf, summaryOf, SUMMARY_HEADER, text } from "@/lib/route";

export const runtime = "nodejs";

const CONTROL = /[\u0000-\u001f\u007f]/;

function wrongPassword(error: unknown, given: string) {
  if (error instanceof DocToolsError && /password protected/i.test(error.message)) {
    return problem(given ? "Wrong password. Check it and try again." : "This PDF needs its password");
  }
  return handleError(error);
}

const flag = (form: FormData, name: string, fallback: boolean) => {
  const value = text(form, name);
  return value ? value === "true" || value === "1" || value === "on" : fallback;
};

/**
 * Flatten form fields and comments into the page.
 * Fields: file, action ("scan" | "flatten"), forms, annotations, keepLinks, rasterize ("true"/"false"),
 * dpi, pages, password.
 * scan: JSON from `doctools pdf flatten --scan --json` (nothing is written).
 * flatten: the flattened PDF, with the command's summary in the X-Doctools-Summary header.
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const action = text(form, "action");
  const pages = text(form, "pages");
  const password = String(form.get("password") ?? "");
  const forms = flag(form, "forms", true);
  const annotations = flag(form, "annotations", true);
  const keepLinks = flag(form, "keepLinks", true);
  const rasterize = flag(form, "rasterize", false);
  const dpiText = text(form, "dpi") || "200";
  const dpi = Number(dpiText);

  if (!file) return problem("Choose a PDF file");
  if (action !== "scan" && action !== "flatten") return problem("Unknown action");
  if (!isPageSpec(pages)) return problem("Invalid pages");
  if (!/^\d+$/.test(dpiText) || dpi < 36 || dpi > 600) return problem("Resolution must be between 36 and 600 dpi");
  if (password.length > 127 || CONTROL.test(password)) return problem("Wrong password. Check it and try again.");
  if (action === "flatten" && !forms && !annotations && !rasterize) {
    return problem("Choose something to flatten");
  }

  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const args = ["pdf", "flatten", input];
      if (pages) args.push("--pages", pages.replace(/\s/g, ""));
      if (password) args.push(`--password=${password}`);

      if (action === "scan") return Response.json(JSON.parse(await doctools([...args, "--scan", "--json"])));

      // Turning pages into images bakes in everything that is visible, whatever is ticked.
      if (forms) args.push("--forms");
      if (annotations) args.push("--annotations");
      if (!keepLinks) args.push("--no-keep-links");
      if (rasterize) args.push("--rasterize", "--dpi", String(dpi));
      const output = join(dir, "output.pdf");
      const stdout = await doctools([...args, "-o", output]);
      return fileResponse(output, `${stemOf(file)}-flattened.pdf`, { [SUMMARY_HEADER]: summaryOf(stdout) });
    });
  } catch (error) {
    return wrongPassword(error, password);
  }
}
