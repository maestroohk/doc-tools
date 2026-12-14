import { join } from "node:path";
import { doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { job } from "@/lib/jobs";
import { fileResponse, handleError, isPageSpec, pdfField, problem, stemOf, text, summaryOf } from "@/lib/route";

export const runtime = "nodejs";
export const maxDuration = 300;

/**
 * Blank page detection and removal.
 * action=detect: returns { threshold, pages: [{ page, ink, blank, empty }], blank: [...] } as JSON.
 * action=save: returns the PDF without the pages in `remove` (e.g. "2,4-5").
 * Other fields: file, password (optional), threshold (percent, detect only).
 * With stream=1, detect streams progress instead (see lib/jobs.ts).
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const action = text(form, "action");
  const password = text(form, "password");
  const thresholdText = text(form, "threshold") || "0.1";
  const threshold = Number(thresholdText);
  const remove = text(form, "remove").replace(/\s/g, "");

  if (!file) return problem("Choose a PDF file");
  if (action !== "detect" && action !== "save") return problem("Unknown action");
  if (!Number.isFinite(threshold) || threshold < 0 || threshold > 100) return problem("Threshold must be between 0 and 100");
  if (!isPageSpec(remove)) return problem("Invalid pages");

  const stem = stemOf(file);
  if (action === "detect") {
    return job(form, request.signal, async ({ dir, run }) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const auth = password ? [`--password=${password}`] : [];
      const stdout = await run(["pdf", "remove-blank", input, "--json", "--threshold", String(threshold), ...auth]);
      return { data: JSON.parse(stdout) };
    });
  }
  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const auth = password ? ["-p", password] : [];
      const output = join(dir, "output.pdf");
      // Nothing to remove: send the file back as it is (decrypted if it had a password).
      const args = remove ? ["pdf", "remove", input, remove, "-o", output, ...auth] : ["pdf", "keep", input, "1-", "-o", output, ...auth];
      const stdout = await doctools(args);
      const summary = summaryOf(stdout);
      return fileResponse(output, `${stem}-no-blanks.pdf`, { "X-Doctools-Summary": summary });
    });
  } catch (error) {
    return handleError(error);
  }
}
