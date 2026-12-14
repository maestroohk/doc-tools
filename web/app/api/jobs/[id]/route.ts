import { createReadStream } from "node:fs";
import { stat } from "node:fs/promises";
import { extname } from "node:path";
import { Readable } from "node:stream";
import { takeFile } from "@/lib/jobs";
import { problem } from "@/lib/route";

export const runtime = "nodejs";

const TYPES: Record<string, string> = {
  ".pdf": "application/pdf",
  ".zip": "application/zip",
  ".csv": "text/csv; charset=utf-8",
  ".jpg": "image/jpeg",
};

/** The file a finished job left behind (see lib/jobs.ts). It can be downloaded once; then it is deleted. */
export async function GET(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!/^[0-9a-f-]{36}$/.test(id)) return problem("Unknown job", 404);
  const file = takeFile(id);
  if (!file) return problem("This result has expired; run the tool again", 404);

  let size: number;
  try {
    size = (await stat(file.path)).size;
  } catch {
    await file.release();
    return problem("This result has expired; run the tool again", 404);
  }
  const stream = createReadStream(file.path);
  // Delete once sent (or when the download is abandoned); the stream must be closed first on Windows.
  stream.on("close", () => void file.release());
  return new Response(Readable.toWeb(stream) as ReadableStream<Uint8Array>, {
    headers: {
      "Content-Type": TYPES[extname(file.name).toLowerCase()] ?? "application/octet-stream",
      "Content-Length": String(size),
      "Content-Disposition": `attachment; filename*=UTF-8''${encodeURIComponent(file.name)}`,
      "Cache-Control": "no-store",
    },
  });
}
