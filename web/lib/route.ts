/** Helpers for API routes that run a doctools command and send back a file. */

import { readFile } from "node:fs/promises";
import { extname } from "node:path";
import { DocToolsError } from "@/lib/doctools";

const TYPES: Record<string, string> = {
  ".pdf": "application/pdf",
  ".zip": "application/zip",
  ".txt": "text/plain; charset=utf-8",
  ".md": "text/markdown; charset=utf-8",
  ".csv": "text/csv; charset=utf-8",
  ".json": "application/json",
  ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  ".jpg": "image/jpeg",
  ".png": "image/png",
};

/** 400 response with a message the UI shows as-is. */
export function problem(message: string, status = 400) {
  return Response.json({ error: message }, { status });
}

/** Send a file from disk as a download named `name`. Extra headers (e.g. a summary) are optional. */
export async function fileResponse(path: string, name: string, headers: Record<string, string> = {}) {
  const bytes = await readFile(path);
  return new Response(new Uint8Array(bytes), {
    headers: {
      "Content-Type": TYPES[extname(name).toLowerCase()] ?? "application/octet-stream",
      "Content-Disposition": `attachment; filename*=UTF-8''${encodeURIComponent(name)}`,
      ...Object.fromEntries(Object.entries(headers).map(([k, v]) => [k, encodeURIComponent(v)])),
    },
  });
}

/** Turn doctools errors into 400s; anything else is a real bug and is re-thrown. */
export function handleError(error: unknown) {
  if (error instanceof DocToolsError) return problem(error.message);
  throw error;
}

/** The uploaded PDF in field `name`, or null. */
export function pdfField(form: FormData, name = "file"): File | null {
  const file = form.get(name);
  return file instanceof File && file.size > 0 ? file : null;
}

/** Every uploaded file in fields file0, file1, … (in order). */
export function fileFields(form: FormData, prefix = "file", max = 200): File[] {
  const files: File[] = [];
  for (let i = 0; i < max; i++) {
    const file = form.get(`${prefix}${i}`);
    if (!(file instanceof File)) break;
    files.push(file);
  }
  return files;
}

/** A form field as a trimmed string ("" if missing). */
export function text(form: FormData, name: string): string {
  return String(form.get(name) ?? "").trim();
}

/** Closed page ranges like "1-3,5" (what the UI sends). Empty is allowed. */
export function isPageSpec(spec: string): boolean {
  return !spec || /^\d+(-\d+)?(,\d+(-\d+)?)*$/.test(spec.replace(/\s/g, ""));
}

/** File name without .pdf, made safe for output names. */
export function stemOf(file: File): string {
  return file.name.replace(/\.pdf$/i, "").replace(/[\\/:*?"<>|]/g, "_") || "document";
}

/**
 * The bracketed summary at the end of a command's "Saved <path> (…)" line, e.g. "cleaned 3 pages;
 * straightened 3 (average 3.4°, max 5.0°)". Summaries may contain brackets of their own, so this
 * takes everything from the first "(" after the path to the last ")".
 */
export function summaryOf(stdout: string): string {
  const lines = stdout.trim().split(/\r?\n/);
  const line = [...lines].reverse().find((l) => l.startsWith("Saved ")) ?? lines[lines.length - 1] ?? "";
  const match = /^(?:Saved [^(]*?)?\((.*)\)\s*$/.exec(line.trim());
  return match?.[1] ?? "";
}

/** Reads a summary header set with fileResponse(..., { "X-Doctools-Summary": "…" }) on the client. */
export const SUMMARY_HEADER = "X-Doctools-Summary";
