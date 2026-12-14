import { join } from "node:path";
import { doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { fileResponse, handleError, pdfField, problem, stemOf, text } from "@/lib/route";

export const runtime = "nodejs";

/** Pages in a new order, e.g. "3,1-2,5-" (pages may repeat; a trailing "N-" runs to the end). */
const ORDER = /^\d+(-\d*)?(,\d+(-\d*)?)*$/;

/**
 * Save the pages of one PDF in a new order (leaving out any that are not listed).
 * Form fields: file, password (optional), order.
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const order = text(form, "order").replace(/\s/g, "");
  const password = text(form, "password");

  if (!file) return problem("Choose a PDF file");
  if (!order) return problem("Keep at least one page");
  if (!ORDER.test(order)) return problem("Invalid page order");

  const name = `${stemOf(file)}-reordered.pdf`;
  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const output = join(dir, "output.pdf");
      await doctools(["pdf", "reorder", input, order, "-o", output, ...(password ? ["-p", password] : [])]);
      return fileResponse(output, name);
    });
  } catch (error) {
    return handleError(error);
  }
}
