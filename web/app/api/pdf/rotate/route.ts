import { join } from "node:path";
import { doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { fileResponse, handleError, pdfField, problem, stemOf, text } from "@/lib/route";

export const runtime = "nodejs";

/** "1-3:90,5:180,7:270": pages and the clockwise angle to add to each. */
const ANGLES = /^\d+(-\d+)?:-?\d+(,\d+(-\d+)?:-?\d+)*$/;

/**
 * Rotate pages by their own angles.
 * Form fields: file, password (optional), angles.
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const angles = text(form, "angles").replace(/\s/g, "");
  const password = text(form, "password");

  if (!file) return problem("Choose a PDF file");
  if (!angles) return problem("Rotate at least one page first");
  if (!ANGLES.test(angles)) return problem("Invalid rotation list");
  if (angles.split(",").some((item) => Number(item.split(":")[1]) % 90 !== 0)) return problem("Angles must be multiples of 90 degrees");

  const name = `${stemOf(file)}-rotated.pdf`;
  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const output = join(dir, "output.pdf");
      await doctools(["pdf", "rotate-each", input, "--angles", angles, "-o", output, ...(password ? ["-p", password] : [])]);
      return fileResponse(output, name);
    });
  } catch (error) {
    return handleError(error);
  }
}
