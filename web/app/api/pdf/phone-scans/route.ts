import { join } from "node:path";
import { saveUpload } from "@/lib/doctools";
import { job } from "@/lib/jobs";
import { fileFields, pdfField, problem, summaryOf, text } from "@/lib/route";

export const runtime = "nodejs";
export const maxDuration = 600;

const SIZES = new Set(["auto", "a4", "letter", "legal"]);
const MODES = new Set(["color", "gray", "bw"]);
const IMAGE_EXT = /\.(jpe?g|png|tiff?|bmp|webp|gif)$/i;
const MAX_IMAGES = 300;

/**
 * Fix photos of pages taken with a phone.
 * Form fields: file (one PDF of photos) or image0..imageN (photos, in order), size (auto | a4 | letter | legal),
 * mode (color | gray | bw), enhance ("true" or "false"), password?, name? (output stem),
 * action: "fix" (returns the PDF, summary in X-Doctools-Summary) or "preview" with page (a before/after JPEG).
 * With stream=1, streams progress instead (see lib/jobs.ts).
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const pdf = pdfField(form);
  const images = fileFields(form, "image", MAX_IMAGES + 1);
  const action = text(form, "action") || "fix";
  const size = text(form, "size") || "auto";
  const mode = text(form, "mode") || "color";
  const enhance = text(form, "enhance") || "true";
  const page = text(form, "page");
  const password = text(form, "password");
  const stem = (text(form, "name") || (pdf ? pdf.name.replace(/\.pdf$/i, "") : "") || "phone-scan").replace(/[\\/:*?"<>|]/g, "_");

  if (!pdf && !images.length) return problem("Choose a PDF or some photos");
  if (pdf && images.length) return problem("Choose a PDF or photos, not both");
  if (images.length > MAX_IMAGES) return problem(`At most ${MAX_IMAGES} photos at a time`);
  if (images.some((image) => !image.size)) return problem("One of the photos is empty");
  const notImages = images.filter((image) => !IMAGE_EXT.test(image.name)).map((image) => image.name);
  if (notImages.length) return problem(`Not a supported photo: ${notImages.join(", ")}`);
  if (action !== "fix" && action !== "preview") return problem(`Unknown action '${action}'`);
  if (!SIZES.has(size)) return problem(`Unknown page size '${size}'`);
  if (!MODES.has(mode)) return problem(`Unknown colour mode '${mode}'`);
  if (enhance !== "true" && enhance !== "false") return problem("Invalid enhance setting");
  if (action === "preview" && !/^\d{1,5}$/.test(page)) return problem("Choose a page to preview");
  const count = pdf ? Infinity : images.length;
  if (action === "preview" && (Number(page) < 1 || Number(page) > count)) return problem("That page does not exist");

  // Show the user's file names instead of the temporary ones.
  const message = (text: string) =>
    pdf ? text : text.replace(/image-(\d+)\.[a-z0-9]+/gi, (_, i) => images[Number(i)]?.name ?? "photo");

  return job(
    form,
    request.signal,
    async ({ dir, run }) => {
      const inputs: string[] = [];
      if (pdf) {
        inputs.push(await saveUpload(dir, pdf, "input.pdf"));
      } else {
        for (const [i, image] of images.entries()) {
          const ext = IMAGE_EXT.exec(image.name)![0].toLowerCase();
          inputs.push(await saveUpload(dir, image, `image-${i}${ext}`));
        }
      }
      const output = join(dir, action === "preview" ? "preview.jpg" : "output.pdf");
      const args = ["pdf", "phone-scan", ...inputs, "-o", output, "--size", size, "--mode", mode];
      if (enhance === "false") args.push("--no-enhance");
      if (action === "preview") args.push("--preview", page);
      if (password) args.push(`--password=${password}`);
      const stdout = await run(args);
      const name = action === "preview" ? `${stem}-preview-p${page}.jpg` : `${stem}-fixed.pdf`;
      return { file: output, name, summary: summaryOf(stdout) };
    },
    { message },
  );
}
