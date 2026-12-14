import { join } from "node:path";
import { doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { fileResponse, handleError, pdfField, problem, stemOf, text } from "@/lib/route";

export const runtime = "nodejs";

/** Parts separated by ";", each a page list such as "1-3" or "4,6" (a trailing "N-" runs to the end). */
const RANGES = /^\d+(-\d*)?(,\d+(-\d*)?)*(;\d+(-\d*)?(,\d+(-\d*)?)*)*$/;

/**
 * Split one PDF into several, returned as a .zip.
 * Form fields: file, password (optional), mode ("every" | "ranges" | "bookmarks"), and
 *   every: pages per part; ranges: "1-3;4-8;9-"; level: bookmark depth (default 1).
 * With list=1 and mode=bookmarks, answers with the parts as JSON instead of a .zip.
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const mode = text(form, "mode");
  const password = text(form, "password");
  const list = text(form, "list") === "1";

  if (!file) return problem("Choose a PDF file");
  let options: string[];
  if (mode === "every") {
    const every = Number(text(form, "every"));
    if (!Number.isInteger(every) || every < 1) return problem("Pages per part must be a whole number of 1 or more");
    options = ["split", "--every", String(every)];
  } else if (mode === "ranges") {
    const ranges = text(form, "ranges").replace(/\s/g, "");
    if (!RANGES.test(ranges)) return problem("Invalid ranges; use e.g. 1-3;4-8;9-");
    options = ["split", "--ranges", ranges];
  } else if (mode === "bookmarks") {
    const level = Number(text(form, "level") || 1);
    if (!Number.isInteger(level) || level < 1 || level > 9) return problem("Bookmark level must be between 1 and 9");
    options = ["split-bookmarks", "--level", String(level)];
  } else {
    return problem("Choose how to split");
  }
  if (list && mode !== "bookmarks") return problem("Only bookmark splits can be listed");

  const stem = stemOf(file);
  const lock = password ? ["-p", password] : [];
  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, `${stem}.pdf`);
      const [command, ...rest] = options;
      if (list) {
        const json = await doctools(["pdf", command, input, ...rest, "--list", "--json", ...lock]);
        return Response.json({ parts: JSON.parse(json) });
      }
      const output = join(dir, "output.zip");
      await doctools(["pdf", command, input, ...rest, "--zip", "-o", output, ...lock]);
      return fileResponse(output, `${stem}-split.zip`);
    });
  } catch (error) {
    return handleError(error);
  }
}
