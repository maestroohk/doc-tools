import { join } from "node:path";
import { DocToolsError, doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { fileResponse, handleError, pdfField, problem, stemOf, SUMMARY_HEADER, text } from "@/lib/route";

export const runtime = "nodejs";

const CATEGORIES = new Set(["metadata", "xmp", "attachments", "javascript", "thumbnails", "annotations", "links", "forms"]);

function wrongPassword(error: unknown, given: string) {
  if (error instanceof DocToolsError && /password protected/i.test(error.message)) {
    return problem(given ? "Wrong password. Check it and try again." : "This PDF needs its password");
  }
  return handleError(error);
}

/**
 * scan: JSON describing the hidden data found (nothing is written).
 * strip: a fresh copy without the chosen categories (field "remove", comma-separated).
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const action = text(form, "action");
  const password = String(form.get("password") ?? "");
  const remove = text(form, "remove").split(",").filter(Boolean);

  if (!file) return problem("Choose a PDF file");
  if (action !== "scan" && action !== "strip") return problem("Unknown action");
  if (password.length > 127 || /[\u0000-\u001f\u007f]/.test(password)) return problem("Wrong password. Check it and try again.");
  if (action === "strip") {
    if (!remove.length) return problem("Choose something to remove");
    const unknown = remove.find((name) => !CATEGORIES.has(name));
    if (unknown) return problem(`Unknown category '${unknown}'`);
  }

  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const args = ["pdf", "strip", input];
      if (password) args.push(`--password=${password}`);

      if (action === "scan") return Response.json(JSON.parse(await doctools([...args, "--scan", "--json"])));

      const output = join(dir, "output.pdf");
      const stdout = await doctools([...args, "-o", output, ...remove.map((name) => `--${name}`)]);
      const removed = stdout
        .split(/\r?\n/)
        .filter((line) => line.startsWith("Removed "))
        .map((line) => line.slice("Removed ".length));
      return fileResponse(output, `${stemOf(file)}-clean.pdf`, { [SUMMARY_HEADER]: JSON.stringify(removed) });
    });
  } catch (error) {
    return wrongPassword(error, password);
  }
}
