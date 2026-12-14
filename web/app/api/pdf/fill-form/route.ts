import { writeFile } from "node:fs/promises";
import { join } from "node:path";
import { DocToolsError, doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { fileResponse, handleError, pdfField, problem, stemOf, summaryOf, SUMMARY_HEADER, text } from "@/lib/route";

export const runtime = "nodejs";
export const maxDuration = 600;

const ACTIONS = new Set(["fields", "fill", "match", "batch"]);
const MAX_VALUES = 2 * 1024 * 1024;
const MAX_SHEET = 20 * 1024 * 1024;

function wrongPassword(error: unknown, given: string) {
  if (error instanceof DocToolsError && /password protected/i.test(error.message)) {
    return problem(given ? "Wrong password. Check it and try again." : "This PDF needs its password");
  }
  return handleError(error);
}

/**
 * fields: JSON list of the PDF's form fields.
 * fill: the filled PDF (field "values": JSON object of field name -> value; "flatten": "true").
 * match: JSON report of how a spreadsheet's columns match the fields (field "sheet": .csv or .xlsx).
 * batch: a .zip with one filled PDF per spreadsheet row ("sheet", optional "nameColumn", "flatten").
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const action = text(form, "action");
  const password = String(form.get("password") ?? "");
  const flatten = text(form, "flatten") === "true";
  const values = String(form.get("values") ?? "");
  const nameColumn = text(form, "nameColumn");
  const sheet = form.get("sheet");

  if (!file) return problem("Choose a PDF file");
  if (!ACTIONS.has(action)) return problem("Unknown action");
  if (password.length > 127 || /[\u0000-\u001f\u007f]/.test(password)) return problem("Wrong password. Check it and try again.");

  if (action === "fill") {
    if (values.length > MAX_VALUES) return problem("Too many values");
    try {
      const parsed: unknown = JSON.parse(values || "{}");
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return problem("Invalid values");
      const ok = Object.values(parsed).every(
        (v) =>
          v === null ||
          ["string", "boolean", "number"].includes(typeof v) ||
          (Array.isArray(v) && v.every((item) => typeof item === "string")),
      );
      if (!ok) return problem("Invalid values");
    } catch {
      return problem("Invalid values");
    }
  }

  let sheetName = "";
  if (action === "match" || action === "batch") {
    if (!(sheet instanceof File) || sheet.size === 0) return problem("Choose a CSV or Excel file");
    if (sheet.size > MAX_SHEET) return problem("The spreadsheet is too large (20 MB at most)");
    const extension = /\.(csv|xlsx)$/i.exec(sheet.name)?.[1]?.toLowerCase();
    if (!extension) return problem(`${sheet.name} is not a .csv or .xlsx file`);
    sheetName = `sheet.${extension}`;
    if (nameColumn.length > 200 || /[\u0000-\u001f\u007f]/.test(nameColumn)) return problem("Invalid name column");
  }

  try {
    return await withWorkspace(async (dir) => {
      const stem = stemOf(file);
      const input = await saveUpload(dir, file, `${stem}.pdf`);
      const passwordArgs = password ? [`--password=${password}`] : [];

      if (action === "fields") {
        return Response.json(JSON.parse(await doctools(["pdf", "form-fields", input, "--json", ...passwordArgs])));
      }

      if (action === "fill") {
        const data = join(dir, "values.json");
        await writeFile(data, values || "{}", "utf-8");
        const output = join(dir, "output.pdf");
        const args = ["pdf", "fill-form", input, "--data", data, "-o", output, ...passwordArgs];
        if (flatten) args.push("--flatten");
        const stdout = await doctools(args);
        return fileResponse(output, `${stem}-filled.pdf`, { [SUMMARY_HEADER]: summaryOf(stdout) });
      }

      const sheetPath = await saveUpload(dir, sheet as File, sheetName);
      const args = ["pdf", "fill-form", input, "--csv", sheetPath, ...passwordArgs];
      if (action === "match") return Response.json(JSON.parse(await doctools([...args, "--dry-run", "--json"])));

      const output = join(dir, "output.zip");
      if (nameColumn) args.push(`--name-column=${nameColumn}`);
      if (flatten) args.push("--flatten");
      const stdout = await doctools([...args, "--zip", "-o", output]);
      return fileResponse(output, `${stem}-filled.zip`, { [SUMMARY_HEADER]: summaryOf(stdout) });
    });
  } catch (error) {
    return wrongPassword(error, password);
  }
}
