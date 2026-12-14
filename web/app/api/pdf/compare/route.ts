import { mkdir } from "node:fs/promises";
import { basename, join } from "node:path";
import { DocToolsError, doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { fileResponse, handleError, pdfField, problem, stemOf, summaryOf, text } from "@/lib/route";

export const runtime = "nodejs";
export const maxDuration = 300;

const MODES = new Set(["text", "visual", "both"]);

/**
 * Compare two PDFs.
 * Form fields: old, new (PDFs), passwordOld, passwordNew (optional), mode (text | visual | both),
 * action: "compare" returns `doctools pdf compare --json`; "report" returns the PDF report.
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const oldFile = pdfField(form, "old");
  const newFile = pdfField(form, "new");
  const passwordOld = text(form, "passwordOld");
  const passwordNew = text(form, "passwordNew");
  const mode = text(form, "mode") || "both";
  const action = text(form, "action") || "compare";

  if (!oldFile) return problem("Choose the original PDF");
  if (!newFile) return problem("Choose the changed PDF");
  if (!MODES.has(mode)) return problem("Mode must be text, visual or both");
  if (action !== "compare" && action !== "report") return problem("Unknown action");

  try {
    return await withWorkspace(async (dir) => {
      // Separate folders keep the original file names (they appear in the results) even when both are the same.
      await mkdir(join(dir, "original"));
      await mkdir(join(dir, "changed"));
      const oldPath = await saveUpload(dir, oldFile, join("original", `${stemOf(oldFile)}.pdf`));
      const newPath = await saveUpload(dir, newFile, join("changed", `${stemOf(newFile)}.pdf`));
      const args = ["pdf", "compare", oldPath, newPath, `--mode=${mode}`];
      if (passwordOld) args.push(`--password-old=${passwordOld}`);
      if (passwordNew) args.push(`--password-new=${passwordNew}`);

      if (action === "compare") {
        const result = JSON.parse(await doctools([...args, "--json"]));
        result.old.name = oldFile.name;
        result.new.name = newFile.name;
        return Response.json(result);
      }
      const report = join(dir, "report.pdf");
      const stdout = await doctools([...args, `--report=${report}`]);
      return fileResponse(report, `${stemOf(newFile)}-compared.pdf`, { "X-Doctools-Summary": summaryOf(stdout) });
    });
  } catch (error) {
    if (error instanceof DocToolsError) {
      // Name the side that failed by the user's file, not the temporary path.
      const message = error.message.replace(/\S*[\\/](original|changed)[\\/]([^\\/\s]+\.pdf)/g, (_, __, name) => basename(name));
      return problem(message);
    }
    return handleError(error);
  }
}
