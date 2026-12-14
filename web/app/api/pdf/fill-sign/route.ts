import { writeFile } from "node:fs/promises";
import { join } from "node:path";
import { doctools, saveUpload, withWorkspace } from "@/lib/doctools";
import { SUMMARY_HEADER, fileFields, fileResponse, handleError, pdfField, problem, stemOf, summaryOf } from "@/lib/route";

export const runtime = "nodejs";
export const maxDuration = 300;

const TYPES = new Set(["text", "date", "check", "cross", "line", "image"]);
const FONTS = new Set(["helvetica", "times", "courier", "helvetica-bold", "times-bold", "courier-bold"]);
const IMAGE_TYPES: Record<string, string> = { "image/png": ".png", "image/jpeg": ".jpg" };
const MAX_ITEMS = 5000;
const MAX_IMAGES = 50;
const MAX_TEXT = 5000;

type Item = Record<string, unknown>;

const isNumber = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);

/**
 * Check one item from the client and copy only the fields the command understands. Ranges are
 * checked again (with item numbers) by `doctools pdf place`; this keeps out anything unexpected,
 * in particular file paths: images are referenced by upload index and mapped to paths here.
 */
function clean(raw: unknown, index: number, images: string[]): Item | string {
  const label = `Item ${index + 1}`;
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return `${label} is not an object`;
  const item = raw as Item;
  const type = item.type;
  if (typeof type !== "string" || !TYPES.has(type)) return `${label} has an unknown type`;
  if (!Number.isInteger(item.page) || (item.page as number) < 1) return `${label} has an invalid page`;
  const out: Item = { type, page: item.page };
  for (const key of ["x", "y", "w", "h"]) {
    const value = item[key] ?? (key === "w" || key === "h" ? 0 : undefined);
    if (!isNumber(value) || Math.abs(value) > 2) return `${label} has an invalid ${key}`;
    out[key] = value;
  }
  if (item.color !== undefined) {
    if (typeof item.color !== "string" || !/^#[0-9a-f]{6}$/i.test(item.color)) return `${label} has an invalid colour`;
    out.color = item.color;
  }
  if (type === "text" || type === "date") {
    if (typeof item.text !== "string" || !item.text.trim()) return `${label} has no text`;
    if (item.text.length > MAX_TEXT) return `${label} has too much text`;
    out.text = item.text;
    if (item.size !== undefined) {
      if (!isNumber(item.size)) return `${label} has an invalid size`;
      out.size = item.size;
    }
    if (item.font !== undefined) {
      if (typeof item.font !== "string" || !FONTS.has(item.font)) return `${label} has an unknown font`;
      out.font = item.font;
    }
    if (item.bold !== undefined) out.bold = item.bold === true;
  } else if (type === "check" || type === "cross" || type === "line") {
    if (item.width !== undefined) {
      if (!isNumber(item.width)) return `${label} has an invalid line width`;
      out.width = item.width;
    }
  } else {
    const image = item.image;
    if (!Number.isInteger(image) || (image as number) < 0 || (image as number) >= images.length) {
      return `${label} refers to a missing image`;
    }
    out.path = images[image as number];
  }
  return out;
}

/**
 * Place text, dates, ticks, crosses, lines and images (signatures) on pages, flattened into the content.
 * Fields: file, password?, items (JSON list; x/y/w/h are fractions of the displayed page from its
 * top-left corner; image items use "image": n for the upload in field image<n>), image0..N (PNG/JPG).
 */
export async function POST(request: Request) {
  const form = await request.formData();
  const file = pdfField(form);
  const password = String(form.get("password") ?? "");
  const images = fileFields(form, "image", MAX_IMAGES + 1);

  if (!file) return problem("Choose a PDF file");
  if (images.length > MAX_IMAGES) return problem(`Too many images (at most ${MAX_IMAGES})`);
  if (images.some((image) => !IMAGE_TYPES[image.type])) return problem("Images must be PNG or JPG");
  let raw: unknown;
  try {
    raw = JSON.parse(String(form.get("items") ?? ""));
  } catch {
    return problem("Items are not valid JSON");
  }
  if (!Array.isArray(raw) || raw.length === 0) return problem("Add something to the page first");
  if (raw.length > MAX_ITEMS) return problem(`Too many items (at most ${MAX_ITEMS})`);

  const stem = stemOf(file);
  try {
    return await withWorkspace(async (dir) => {
      const paths: string[] = [];
      for (const [i, image] of images.entries()) paths.push(await saveUpload(dir, image, `image${i}${IMAGE_TYPES[image.type]}`));
      const items: Item[] = [];
      for (const [i, item] of raw.entries()) {
        const result = clean(item, i, paths);
        if (typeof result === "string") return problem(result);
        items.push(result);
      }
      const input = await saveUpload(dir, file, "input.pdf");
      const itemsPath = join(dir, "items.json");
      await writeFile(itemsPath, JSON.stringify(items), "utf-8");
      const output = join(dir, "output.pdf");
      const args = ["pdf", "place", input, "--items", itemsPath, "-o", output];
      if (password) args.push(`--password=${password}`);
      const summary = summaryOf(await doctools(args));
      return fileResponse(output, `${stem}-signed.pdf`, { [SUMMARY_HEADER]: summary });
    });
  } catch (error) {
    return handleError(error);
  }
}
