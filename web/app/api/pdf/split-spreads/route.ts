import { join } from "node:path";
import { doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { SUMMARY_HEADER, fileResponse, handleError, isPageSpec, pdfField, problem, stemOf, text } from "@/lib/route";

export const runtime = "nodejs";
export const maxDuration = 300;

const GUTTERS = new Set(["auto", "middle"]);
const ORDERS = new Set(["ltr", "rtl"]);

/**
 * Split two-page book spreads into single pages.
 * Form fields: file, password?, pages?, gutter (auto|middle), order (ltr|rtl), overlap (0-20),
 * action: "split" (returns the PDF) or "detect" (returns [{ page, cut }] as JSON; cut is the
 * fraction of the width from the left, or null for pages that are not spreads).
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const action = text(form, "action") || "split";
  const pages = text(form, "pages").replace(/\s/g, "");
  const gutter = text(form, "gutter") || "auto";
  const order = text(form, "order") || "ltr";
  const overlap = text(form, "overlap") || "0";
  const password = text(form, "password");

  if (!file) return problem("Choose a PDF file");
  if (action !== "split" && action !== "detect") return problem(`Unknown action '${action}'`);
  if (!isPageSpec(pages)) return problem("Invalid pages");
  if (!GUTTERS.has(gutter)) return problem("Invalid gutter option");
  if (!ORDERS.has(order)) return problem("Invalid reading order");
  if (!/^\d{1,2}(\.\d+)?$/.test(overlap) || Number(overlap) > 20) return problem("Overlap must be between 0 and 20%");

  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const common = [...(pages ? ["--pages", pages] : []), "--gutter", gutter, ...(password ? ["-p", password] : [])];
      if (action === "detect") {
        const stdout = await doctools(["pdf", "split-spreads", input, ...common, "--detect", "--json"]);
        return Response.json(JSON.parse(stdout));
      }
      const output = join(dir, "output.pdf");
      const stdout = await doctools(["pdf", "split-spreads", input, ...common, "--order", order, "--overlap", overlap, "-o", output]);
      const summary = /\(([^)]*)\)\s*$/.exec(stdout.trim())?.[1] ?? "";
      return fileResponse(output, `${stemOf(file)}-split.pdf`, { [SUMMARY_HEADER]: summary });
    });
  } catch (error) {
    return handleError(error);
  }
}
