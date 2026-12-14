import { writeFile } from "node:fs/promises";
import { join } from "node:path";
import { DocToolsError, doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { fileResponse, handleError, isPageSpec, pdfField, problem, stemOf, summaryOf, SUMMARY_HEADER, text } from "@/lib/route";

export const runtime = "nodejs";

const CONTROL = /[\u0000-\u001f\u007f]/;
const KINDS = new Set(["email", "phone", "card", "iban", "ssn", "date", "url"]);
const MAX_BOXES = 5000;
const MAX_TERMS = 50;

type Box = { page: number; x: number; y: number; w: number; h: number };

function wrongPassword(error: unknown, given: string) {
  if (error instanceof DocToolsError && /password protected/i.test(error.message)) {
    return problem(given ? "Wrong password. Check it and try again." : "This PDF needs its password");
  }
  return handleError(error);
}

/** The boxes field: a JSON list of {page, x, y, w, h} with fractions of the visible page. */
function parseBoxes(raw: string): Box[] | string {
  let data: unknown;
  try {
    data = JSON.parse(raw);
  } catch {
    return "Invalid boxes";
  }
  if (!Array.isArray(data) || data.length === 0) return "Draw or choose at least one area to redact";
  if (data.length > MAX_BOXES) return `Too many boxes (${MAX_BOXES} at most)`;
  const boxes: Box[] = [];
  for (const item of data) {
    if (typeof item !== "object" || item === null) return "Invalid boxes";
    const { page, x, y, w, h } = item as Record<string, unknown>;
    const nums = [x, y, w, h];
    if (!Number.isInteger(page) || (page as number) < 1) return "Invalid boxes";
    if (!nums.every((n) => typeof n === "number" && Number.isFinite(n) && n >= -0.01 && n <= 1.01)) return "Invalid boxes";
    boxes.push({ page: page as number, x: x as number, y: y as number, w: w as number, h: h as number });
  }
  return boxes;
}

/**
 * Find sensitive text, or redact areas of a PDF.
 * Fields: file, password, action ("find" | "redact").
 * find: patterns (comma-separated kinds), terms (JSON list of strings), regex (optional), pages.
 *   Returns the JSON of `doctools pdf find-sensitive --json` (matches with boxes, pages with no text).
 * redact: boxes (JSON list of {page, x, y, w, h}), fill ("black" | "white"), label, scrub ("1" | "0"),
 *   rasterize ("1" | "0"). Returns the redacted PDF; the summary in the X-Doctools-Summary header.
 * Matched text is only ever sent back to the browser that asked; nothing is logged.
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const action = text(form, "action");
  const password = String(form.get("password") ?? "");

  if (!file) return problem("Choose a PDF file");
  if (action !== "find" && action !== "redact") return problem("Unknown action");
  if (password.length > 127 || CONTROL.test(password)) return problem("Wrong password. Check it and try again.");

  if (action === "find") {
    const patterns = text(form, "patterns");
    const pages = text(form, "pages");
    const regex = text(form, "regex");
    let terms: string[] = [];
    const rawTerms = text(form, "terms");
    if (rawTerms) {
      try {
        const parsed = JSON.parse(rawTerms);
        if (!Array.isArray(parsed) || !parsed.every((t) => typeof t === "string")) return problem("Invalid search terms");
        terms = parsed.map((t: string) => t.trim()).filter(Boolean);
      } catch {
        return problem("Invalid search terms");
      }
    }
    const kinds = patterns ? patterns.split(",").filter(Boolean) : [];
    if (!kinds.every((k) => KINDS.has(k))) return problem("Unknown pattern");
    if (terms.length > MAX_TERMS) return problem(`Too many search terms (${MAX_TERMS} at most)`);
    if (terms.some((t) => t.length > 200 || CONTROL.test(t))) return problem("Search terms must be short lines of text");
    if (regex.length > 500 || CONTROL.test(regex)) return problem("Invalid pattern");
    if (!isPageSpec(pages)) return problem("Invalid pages");
    if (!kinds.length && !terms.length && !regex) return problem("Choose what to look for");

    try {
      return await withWorkspace(async (dir) => {
        const input = await saveUpload(dir, file, "input.pdf");
        const args = ["pdf", "find-sensitive", input, "--json", `--patterns=${kinds.length ? kinds.join(",") : "custom"}`];
        // "--x=value" keeps a value starting with "-" from being read as an option.
        for (const term of terms) args.push(`--terms=${term}`);
        if (regex) args.push(`--regex=${regex}`);
        if (pages) args.push("--pages", pages.replace(/\s/g, ""));
        if (password) args.push(`--password=${password}`);
        return Response.json(JSON.parse(await doctools(args)));
      });
    } catch (error) {
      return wrongPassword(error, password);
    }
  }

  const boxes = parseBoxes(text(form, "boxes"));
  if (typeof boxes === "string") return problem(boxes);
  const fill = text(form, "fill") || "black";
  const label = text(form, "label");
  const scrub = text(form, "scrub") !== "0";
  const rasterize = text(form, "rasterize") === "1";
  if (fill !== "black" && fill !== "white") return problem("Fill must be black or white");
  if (label.length > 40 || CONTROL.test(label)) return problem("The label must be a short line of text (40 characters at most)");

  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const boxesPath = join(dir, "boxes.json");
      await writeFile(boxesPath, JSON.stringify(boxes), "utf-8");
      const output = join(dir, "output.pdf");
      const args = ["pdf", "redact", input, "--boxes", boxesPath, "--fill", fill, "-o", output];
      if (label) args.push(`--label=${label}`);
      args.push(scrub ? "--scrub" : "--no-scrub");
      if (rasterize) args.push("--rasterize");
      if (password) args.push(`--password=${password}`);
      const stdout = await doctools(args);
      const notes = stdout
        .split(/\r?\n/)
        .filter((line) => line.startsWith("Note: "))
        .map((line) => line.slice(6));
      const summary = [summaryOf(stdout), ...notes].filter(Boolean).join("; ");
      return fileResponse(output, `${stemOf(file)}-redacted.pdf`, { [SUMMARY_HEADER]: summary });
    });
  } catch (error) {
    return wrongPassword(error, password);
  }
}
