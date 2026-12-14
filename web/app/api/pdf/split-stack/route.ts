import { writeFile } from "node:fs/promises";
import { join } from "node:path";
import { doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { fileResponse, handleError, pdfField, problem, stemOf, text } from "@/lib/route";

export const runtime = "nodejs";
export const maxDuration = 600;

type StackPart = { name: string; pages: number[]; ranges: string; separator: number | null; code: string | null };
type StackPlan = { pages: number; separators: number[]; parts: StackPart[] };

/**
 * Split a scanned stack at blank pages or barcode / QR cover sheets.
 * action "plan" returns the planned documents as JSON; action "split" returns them as a .zip
 * (optional field `names`: JSON list of file names, one per planned document).
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const action = text(form, "action") || "plan";
  const at = text(form, "at") || "blank";
  const pattern = text(form, "pattern");
  const keep = text(form, "keepSeparators") === "true";
  const nameFromCode = text(form, "nameFromCode") === "true";
  const threshold = text(form, "threshold");
  const names = text(form, "names");
  const password = text(form, "password");

  if (!file) return problem("Choose a PDF file");
  if (action !== "plan" && action !== "split") return problem(`Unknown action '${action}'`);
  if (at !== "blank" && at !== "code") return problem("Split at blank pages or codes");
  if (pattern.length > 200) return problem("Pattern is too long");
  if (threshold && !(Number(threshold) >= 0 && Number(threshold) <= 100)) return problem("Threshold must be 0-100");

  let nameList: string[] | null = null;
  if (names) {
    try {
      const parsed: unknown = JSON.parse(names);
      if (!Array.isArray(parsed) || parsed.length > 10000 || !parsed.every((n) => typeof n === "string" && n.length <= 200)) {
        return problem("Invalid names");
      }
      nameList = parsed as string[];
    } catch {
      return problem("Invalid names");
    }
  }

  try {
    return await withWorkspace(async (dir) => {
      const stem = stemOf(file);
      const input = await saveUpload(dir, file, `${stem}.pdf`);
      const args = ["pdf", "split-stack", input, "--at", at];
      if (at === "code" && pattern) args.push("--pattern", pattern);
      if (at === "code" && nameFromCode) args.push("--name-from-code");
      if (at === "blank" && threshold) args.push("--threshold", threshold);
      if (keep) args.push("--keep-separators");
      if (password) args.push("-p", password);
      if (nameList) {
        const namesFile = join(dir, "names.json");
        await writeFile(namesFile, JSON.stringify(nameList), "utf-8");
        args.push("--names", namesFile);
      }
      if (action === "plan") {
        const plan = JSON.parse(await doctools([...args, "--dry-run", "--json"])) as StackPlan;
        return Response.json(plan);
      }
      const output = join(dir, "output.zip");
      await doctools([...args, "--zip", "-o", output]);
      return fileResponse(output, `${stem}-documents.zip`);
    });
  } catch (error) {
    return handleError(error);
  }
}
