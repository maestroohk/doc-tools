import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { DocToolsError, doctools, saveUpload, withWorkspace } from "@/lib/doctools";

export const runtime = "nodejs";

const MODES = new Set(["remove", "keep"]);

export async function POST(request: Request) {
  const form = await request.formData();
  const file = form.get("file");
  const mode = String(form.get("mode") ?? "");
  const pages = String(form.get("pages") ?? "").trim();
  const password = String(form.get("password") ?? "");

  if (!(file instanceof File) || !file.size) return problem("Choose a PDF file");
  if (!MODES.has(mode)) return problem(`Unknown action '${mode}'`);
  if (!pages) return problem("Enter the pages");

  try {
    const pdf = await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const output = join(dir, "output.pdf");
      const args = ["pdf", mode, input, pages, "-o", output];
      if (password) args.push("-p", password);
      await doctools(args);
      return readFile(output);
    });

    const stem = file.name.replace(/\.pdf$/i, "");
    return new Response(new Uint8Array(pdf), {
      headers: {
        "Content-Type": "application/pdf",
        "Content-Disposition": `attachment; filename*=UTF-8''${encodeURIComponent(`${stem}-trimmed.pdf`)}`,
      },
    });
  } catch (error) {
    if (error instanceof DocToolsError) return problem(error.message);
    throw error;
  }
}

function problem(message: string) {
  return Response.json({ error: message }, { status: 400 });
}
