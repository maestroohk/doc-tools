import { join } from "node:path";
import { DocToolsError, doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { fileResponse, handleError, isPageSpec, pdfField, problem, stemOf, SUMMARY_HEADER, text } from "@/lib/route";

export const runtime = "nodejs";

const CONTROL = /[\u0000-\u001f\u007f]/;

function wrongPassword(error: unknown, given: string) {
  if (error instanceof DocToolsError && /password protected/i.test(error.message)) {
    return problem(given ? "Wrong password. Check it and try again." : "This PDF needs its password");
  }
  return handleError(error);
}

/**
 * Find and remove added watermarks.
 * Fields: file, action ("scan" | "remove"), pages, text (optional exact watermark text), password.
 * scan: JSON from `doctools pdf unwatermark --scan --json` (nothing is written).
 * remove: the cleaned PDF; the "Removed …" line in the X-Doctools-Summary header.
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const action = text(form, "action");
  const pages = text(form, "pages");
  const match = text(form, "text");
  const password = String(form.get("password") ?? "");

  if (!file) return problem("Choose a PDF file");
  if (action !== "scan" && action !== "remove") return problem("Unknown action");
  if (!isPageSpec(pages)) return problem("Invalid pages");
  if (match.length > 200) return problem("Watermark text is too long");
  if (CONTROL.test(match)) return problem("Watermark text can't contain control characters");
  if (password.length > 127 || CONTROL.test(password)) return problem("Wrong password. Check it and try again.");

  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const args = ["pdf", "unwatermark", input];
      if (pages) args.push("--pages", pages.replace(/\s/g, ""));
      // "--text=" keeps a text starting with "-" from being read as an option.
      if (match) args.push(`--text=${match}`);
      if (password) args.push(`--password=${password}`);

      if (action === "scan") return Response.json(JSON.parse(await doctools([...args, "--scan", "--json"])));

      const output = join(dir, "output.pdf");
      const stdout = await doctools([...args, "-o", output]);
      const summary = stdout
        .split(/\r?\n/)
        .filter((line) => line.startsWith("Removed ") || line.startsWith("Dropped layer "))
        .join("; ");
      return fileResponse(output, `${stemOf(file)}-unwatermarked.pdf`, { [SUMMARY_HEADER]: summary });
    });
  } catch (error) {
    return wrongPassword(error, password);
  }
}
