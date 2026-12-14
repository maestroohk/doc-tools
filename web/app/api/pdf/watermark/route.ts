import { join } from "node:path";
import { doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { fileResponse, handleError, isPageSpec, pdfField, problem, stemOf, text } from "@/lib/route";

export const runtime = "nodejs";

const POSITIONS = new Set(["center", "top", "bottom", "top-left", "top-right", "bottom-left", "bottom-right", "tile"]);
const IMAGE_TYPES: Record<string, string> = { "image/png": ".png", "image/jpeg": ".jpg" };

/**
 * Stamp text or an image on pages.
 * Fields: file, text | image (PNG/JPG), opacity (0-1), angle, size ("auto" or number), color (#rrggbb),
 * position, behind ("true"), pages, password.
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const image = pdfField(form, "image");
  const stamp = text(form, "text");
  const opacity = Number(text(form, "opacity") || 0.25);
  const angle = Number(text(form, "angle") || 45);
  const size = text(form, "size") || "60";
  const color = text(form, "color") || "#c8102e";
  const position = text(form, "position") || "center";
  const pages = text(form, "pages");
  const password = String(form.get("password") ?? "");

  if (!file) return problem("Choose a PDF file");
  if (!image && !stamp) return problem("Enter a watermark text or choose an image");
  if (image && !IMAGE_TYPES[image.type]) return problem("The image must be a PNG or JPG");
  if (stamp.length > 200) return problem("Watermark text is too long");
  if (!(opacity > 0 && opacity <= 1)) return problem("Opacity must be between 0 and 1");
  if (!Number.isFinite(angle) || Math.abs(angle) > 360) return problem("Angle must be between -360 and 360");
  if (size !== "auto" && !(Number(size) > 0 && Number(size) <= 1000)) return problem("Invalid size");
  if (!/^#[0-9a-f]{6}$/i.test(color)) return problem("Invalid colour");
  if (!POSITIONS.has(position)) return problem("Invalid position");
  if (!isPageSpec(pages)) return problem("Invalid pages");

  const stem = stemOf(file);
  try {
    return await withWorkspace(async (dir) => {
      const input = await saveUpload(dir, file, "input.pdf");
      const output = join(dir, "output.pdf");
      const args = ["pdf", "watermark", input, "-o", output, "--opacity", String(opacity), "--angle", String(angle)];
      args.push("--size", size, "--color", color, "--position", position);
      if (image) args.push("--image", await saveUpload(dir, image, `stamp${IMAGE_TYPES[image.type]}`));
      // "--text=" keeps a text starting with "-" from being read as an option.
      else args.push(`--text=${stamp}`);
      if (form.get("behind") === "true") args.push("--behind");
      if (pages) args.push("--pages", pages.replace(/\s/g, ""));
      if (password) args.push("-p", password);
      await doctools(args);
      return fileResponse(output, `${stem}-watermarked.pdf`);
    });
  } catch (error) {
    return handleError(error);
  }
}
