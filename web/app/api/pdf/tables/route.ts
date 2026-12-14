import { join } from "node:path";
import { doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { fileResponse, handleError, isPageSpec, pdfField, problem, stemOf, text } from "@/lib/route";

export const runtime = "nodejs";
export const maxDuration = 600;

const STRATEGIES = new Set(["lines", "text"]);
const FORMATS = new Set(["xlsx", "csv"]);

/**
 * Tables in a PDF. Form fields: file, action ("preview" | "export"), strategy (lines|text),
 * pages (optional, "1-3,5"), format (xlsx|csv, export only), password (optional).
 * preview → JSON { pages, tables: [{ name, page, index, rows, columns, preview }], warnings, message }
 * export  → the .xlsx workbook or a .zip of CSV files.
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const action = text(form, "action") || "preview";
  const strategy = text(form, "strategy") || "lines";
  const format = text(form, "format") || "xlsx";
  const pages = text(form, "pages").replace(/\s/g, "");
  const password = text(form, "password");

  if (!file) return problem("Choose a PDF file");
  if (action !== "preview" && action !== "export") return problem("Unknown action");
  if (!STRATEGIES.has(strategy)) return problem("Unknown table strategy");
  if (!FORMATS.has(format)) return problem("Unknown format");
  if (!isPageSpec(pages)) return problem("Invalid pages");

  const stem = stemOf(file);
  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, `${stem}.pdf`);
      const common = ["--strategy", strategy, ...(pages ? ["--pages", pages] : []), ...(password ? ["-p", password] : [])];
      if (action === "preview") {
        const stdout = await doctools(["pdf", "tables", input, "--preview", "--json", ...common]);
        return Response.json(JSON.parse(stdout));
      }
      const name = `${stem}-tables.${format === "xlsx" ? "xlsx" : "zip"}`;
      const output = join(dir, name);
      await doctools(["pdf", "tables", input, "--format", format, "-o", output, ...common]);
      return fileResponse(output, name);
    });
  } catch (error) {
    return handleError(error);
  }
}
