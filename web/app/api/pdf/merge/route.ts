import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { DocToolsError, doctools, saveUpload, withWorkspace } from "@/lib/doctools";

export const runtime = "nodejs";

const MAX_FILES = 50;

/**
 * Merge several PDFs into one.
 * Form fields: file0..fileN (PDFs), password0..passwordN (optional), and
 * order: runs of "<file index>:<page or range>", e.g. "0:1-3,1:2,0:4".
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const files: File[] = [];
  for (let i = 0; i < MAX_FILES; i++) {
    const file = form.get(`file${i}`);
    if (!(file instanceof File)) break;
    files.push(file);
  }
  const order = String(form.get("order") ?? "").replace(/\s/g, "");

  if (!files.length) return problem("Add at least one PDF");
  if (files.some((file) => !file.size)) return problem("One of the files is empty");
  if (!/^\d+:\d+(-\d+)?(,\d+:\d+(-\d+)?)*$/.test(order)) return problem("Invalid page order");

  const runs = order.split(",").map((run) => {
    const [index, pages] = run.split(":");
    return { index: Number(index), pages };
  });
  if (runs.some((run) => run.index >= files.length)) return problem("Page order refers to a missing file");

  try {
    const pdf = await withWorkspace(async (dir) => {
      const paths: string[] = [];
      for (const [i, file] of files.entries()) {
        let path = await saveUpload(dir, file, `input-${i}.pdf`);
        const password = String(form.get(`password${i}`) ?? "");
        if (password) {
          const unlocked = join(dir, `unlocked-${i}.pdf`);
          await doctools(["pdf", "unlock", path, "-p", password, "-o", unlocked]);
          path = unlocked;
        }
        paths.push(path);
      }
      const output = join(dir, "merged.pdf");
      const inputs = runs.map((run) => `${paths[run.index]}@${run.pages}`);
      // merge needs two inputs; a single run (one file, one range) is just a "keep".
      const args = inputs.length === 1 ? ["pdf", "reorder", paths[runs[0].index], runs[0].pages, "-o", output] : ["pdf", "merge", ...inputs, "-o", output];
      await doctools(args);
      return readFile(output);
    });

    return new Response(new Uint8Array(pdf), {
      headers: {
        "Content-Type": "application/pdf",
        "Content-Disposition": `attachment; filename*=UTF-8''${encodeURIComponent(mergedName(files))}`,
      },
    });
  } catch (error) {
    if (error instanceof DocToolsError) {
      // Show the user's file names instead of the temporary ones.
      return problem(error.message.replace(/(?:input|unlocked)-(\d+)\.pdf/g, (_, i) => files[Number(i)]?.name ?? "file"));
    }
    throw error;
  }
}

function mergedName(files: File[]): string {
  return `${files[0].name.replace(/\.pdf$/i, "")}-merged.pdf`;
}

function problem(message: string) {
  return Response.json({ error: message }, { status: 400 });
}
