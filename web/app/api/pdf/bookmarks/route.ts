import { writeFile } from "node:fs/promises";
import { join } from "node:path";
import { doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { fileResponse, handleError, pdfField, problem, stemOf, text } from "@/lib/route";

export const runtime = "nodejs";
export const maxDuration = 300;

type Entry = { title: string; page: number; level: number };

/** Outline from the UI as validated entries, or an error message. */
function parseOutline(raw: string): Entry[] | string {
  let data: unknown;
  try {
    data = JSON.parse(raw || "[]");
  } catch {
    return "Invalid outline";
  }
  if (!Array.isArray(data) || data.length > 10000) return "Invalid outline";
  const entries: Entry[] = [];
  for (const [index, item] of data.entries()) {
    const row = index + 1;
    const { title, page, level } = (item ?? {}) as Partial<Entry>;
    const clean = typeof title === "string" ? title.replace(/\s+/g, " ").trim() : "";
    if (!clean) return `Row ${row}: the title is empty`;
    if (clean.length > 500) return `Row ${row}: the title is too long`;
    if (!Number.isInteger(page) || (page as number) < 1) return `Row ${row}: enter a page number`;
    if (!Number.isInteger(level) || (level as number) < 0 || (level as number) > (entries.at(-1)?.level ?? -1) + 1) {
      return `Row ${row}: invalid nesting`;
    }
    entries.push({ title: clean, page: page as number, level: level as number });
  }
  return entries;
}

/**
 * action=list    → JSON [{title, page, level}] (the current bookmarks)
 * action=suggest → JSON [{title, page, level}] (from large-font headings; nothing is saved)
 * action=save    → the PDF with its bookmarks replaced by `outline` (JSON entries; [] removes all)
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const action = text(form, "action");
  const password = text(form, "password");
  if (!file) return problem("Choose a PDF file");
  if (!["list", "suggest", "save"].includes(action)) return problem("Unknown action");

  const outline = action === "save" ? parseOutline(text(form, "outline")) : [];
  if (typeof outline === "string") return problem(outline);

  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const auth = password ? ["-p", password] : [];
      if (action !== "save") {
        const extra = action === "suggest" ? ["--from-headings"] : [];
        const stdout = await doctools(["pdf", "bookmarks", input, ...extra, "--list", "--json", ...auth]);
        return Response.json(JSON.parse(stdout));
      }
      const output = join(dir, "output.pdf");
      const args = ["pdf", "bookmarks", input, "-o", output, ...auth];
      if (outline.length) {
        const outlineFile = join(dir, "outline.txt");
        const lines = outline.map((e) => `${"  ".repeat(e.level)}${e.title} | ${e.page}\n`).join("");
        await writeFile(outlineFile, lines, "utf-8");
        args.push("--set", outlineFile);
      } else {
        args.push("--clear");
      }
      try {
        await doctools(args);
      } catch (error) {
        // "Line 3: …" from the outline file is row 3 on screen.
        if (error instanceof Error && /^Line \d+:/.test(error.message)) return problem(error.message.replace(/^Line/, "Row"));
        throw error;
      }
      return fileResponse(output, `${stemOf(file)}-bookmarks.pdf`);
    });
  } catch (error) {
    return handleError(error);
  }
}
