import { join } from "node:path";
import { doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { fileFields, fileResponse, handleError, problem, text } from "@/lib/route";

export const runtime = "nodejs";
export const maxDuration = 300;

const PAGE_SIZES = new Set(["fit", "a4", "letter"]);
const MAX_IMAGES = 500;

/**
 * Turn images into one PDF, one page each, in field order.
 * Form fields: image0..imageN, pageSize (fit | a4 | letter), margin (mm, optional), name (optional output stem).
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const images = fileFields(form, "image", MAX_IMAGES);
  const pageSize = text(form, "pageSize") || "fit";
  const marginText = text(form, "margin");
  const margin = Number(marginText);
  const stem = (text(form, "name") || "images").replace(/[\\/:*?"<>|]/g, "_");

  if (!images.length) return problem("Add at least one image");
  if (images.some((image) => !image.size)) return problem("One of the images is empty");
  if (!PAGE_SIZES.has(pageSize)) return problem(`Unknown page size '${pageSize}'`);
  if (marginText && (!Number.isFinite(margin) || margin < 0 || margin > 100)) return problem("Margin must be between 0 and 100 mm");

  try {
    return await withWorkspace(async (dir) => {
      const paths: string[] = [];
      for (const [i, image] of images.entries()) {
        // Keep the extension so errors are readable; the content decides the format.
        const ext = /\.[a-z0-9]{1,5}$/i.exec(image.name)?.[0].toLowerCase() ?? ".img";
        paths.push(await saveUpload(dir, image, `image-${i}${ext}`));
      }
      const output = join(dir, "output.pdf");
      const args = ["pdf", "from-images", ...paths, "-o", output, "--page-size", pageSize];
      if (marginText) args.push("--margin", String(margin));
      const stdout = await doctools(args);
      const summary = /\(([^)]*)\)\s*$/.exec(stdout.trim())?.[1] ?? "";
      return fileResponse(output, `${stem}.pdf`, { "X-Doctools-Summary": summary });
    });
  } catch (error) {
    if (error instanceof Error) {
      // Show the user's file names instead of the temporary ones.
      error.message = error.message.replace(/image-(\d+)\.[a-z0-9]+/gi, (_, i) => images[Number(i)]?.name ?? "image");
    }
    return handleError(error);
  }
}
