/**
 * Long-running commands with a progress bar and Cancel.
 *
 * A route wraps its work in `job(form, request.signal, work)`:
 * - Without `stream=1` in the form it behaves like before: the file (or JSON) is the response.
 * - With `stream=1` the response is NDJSON, one event per line:
 *     {"type":"progress","done":3,"total":10,"label":"Reading page 3 of 10"}
 *     {"type":"done","file":"<id>","name":"x.pdf","summary":"…"}   (fetch the file from GET /api/jobs/<id>)
 *     {"type":"done","data":{…}}                                   (JSON results)
 *     {"type":"error","message":"…"}
 *   Aborting the fetch aborts request.signal, which kills the command's whole process tree.
 *
 * Finished files wait in a small server-side store (in-memory map id → file in the temp folder)
 * until they are downloaded once or 10 minutes pass; leftovers are removed when the server exits.
 */

import { randomUUID } from "node:crypto";
import { mkdirSync, readdirSync, rmSync, statSync } from "node:fs";
import { copyFile, mkdtemp, rename, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { basename, join } from "node:path";
import { DocToolsError, JobCancelled, Progress, doctools, runWithProgress, withWorkspace } from "@/lib/doctools";
import { SUMMARY_HEADER, fileResponse, handleError } from "@/lib/route";

const KEEP_MS = 10 * 60 * 1000;
const ROOT = join(tmpdir(), "doctools-jobs");

type StoredFile = { path: string; dir: string; name: string; timer: NodeJS.Timeout };

type JobStore = { files: Map<string, StoredFile> };

/** Route modules are bundled separately, so the store lives on globalThis to be shared between them. */
const globalStore = globalThis as typeof globalThis & { __doctoolsJobs?: JobStore };

function store(): JobStore {
  if (!globalStore.__doctoolsJobs) {
    globalStore.__doctoolsJobs = { files: new Map() };
    mkdirSync(ROOT, { recursive: true });
    sweepLeftovers();
    process.once("exit", () => {
      for (const entry of globalStore.__doctoolsJobs?.files.values() ?? []) {
        rmSync(entry.dir, { recursive: true, force: true });
      }
    });
  }
  return globalStore.__doctoolsJobs;
}

/** Files left behind by a server that crashed or was killed. */
function sweepLeftovers() {
  try {
    for (const name of readdirSync(ROOT)) {
      const dir = join(ROOT, name);
      if (Date.now() - statSync(dir).mtimeMs > KEEP_MS) rmSync(dir, { recursive: true, force: true });
    }
  } catch {
    // nothing to sweep
  }
}

/** Move a finished file out of the request's workspace into the store; returns its id. */
export async function keepFile(path: string, name: string): Promise<string> {
  const files = store().files;
  const id = randomUUID();
  const dir = await mkdtemp(join(ROOT, "job-"));
  const target = join(dir, basename(path));
  try {
    await rename(path, target);
  } catch {
    await copyFile(path, target);
  }
  const timer = setTimeout(() => void discard(id), KEEP_MS);
  timer.unref();
  files.set(id, { path: target, dir, name, timer });
  return id;
}

/** Take a stored file: it can be taken once. Call release() when it has been sent to delete it. */
export function takeFile(id: string): { path: string; name: string; release: () => Promise<void> } | null {
  const files = store().files;
  const entry = files.get(id);
  if (!entry) return null;
  files.delete(id);
  clearTimeout(entry.timer);
  const release = () => rm(entry.dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 }).catch(() => {});
  // Should the download never finish, still clean up in the end.
  setTimeout(() => void release(), KEEP_MS).unref();
  return { path: entry.path, name: entry.name, release };
}

export async function discard(id: string) {
  const files = store().files;
  const entry = files.get(id);
  if (!entry) return;
  files.delete(id);
  clearTimeout(entry.timer);
  await rm(entry.dir, { recursive: true, force: true }).catch(() => {});
}

/** True when the client asked for a streamed job (form field stream=1). */
export function wantsStream(form: FormData): boolean {
  return String(form.get("stream") ?? "") === "1";
}

export type JobOutcome =
  | { file: string; name: string; summary?: string }
  | { data: unknown };

export type JobContext = {
  /** The request's temporary folder (deleted when the work is done, cancelled or failed). */
  dir: string;
  /** Run a doctools command. In a streamed job its progress is sent to the client and Cancel kills it. */
  run: (args: string[]) => Promise<string>;
};

export type JobOptions = {
  /** Rewrite error messages before they reach the user (e.g. temporary file names). */
  message?: (text: string) => string;
};

/**
 * Run `work` in a fresh workspace. Returns the file / JSON response (no stream=1), or an NDJSON
 * progress stream (stream=1). `work` returns { file: path, name, summary } or { data }.
 */
export async function job(
  form: FormData,
  signal: AbortSignal,
  work: (context: JobContext) => Promise<JobOutcome>,
  options: JobOptions = {},
): Promise<Response> {
  const rewrite = options.message ?? ((text: string) => text);
  if (!wantsStream(form)) {
    try {
      return await withWorkspace(async (dir) => {
        const outcome = await work({ dir, run: doctools });
        if ("data" in outcome) return Response.json(outcome.data);
        return fileResponse(outcome.file, outcome.name, outcome.summary ? { [SUMMARY_HEADER]: outcome.summary } : {});
      });
    } catch (error) {
      if (error instanceof DocToolsError) error.message = rewrite(error.message);
      return handleError(error);
    }
  }

  // Cancel when the request is aborted or the client stops reading the stream, whichever comes first.
  const abort = new AbortController();
  if (signal.aborted) abort.abort();
  else signal.addEventListener("abort", () => abort.abort(), { once: true });
  const cancelled = abort.signal;

  const encoder = new TextEncoder();
  let closed = false;
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      const send = (event: object) => {
        if (closed) return;
        try {
          controller.enqueue(encoder.encode(JSON.stringify(event) + "\n"));
        } catch {
          closed = true;
        }
      };
      const finish = () => {
        if (closed) return;
        closed = true;
        try {
          controller.close();
        } catch {
          // the client already went away
        }
      };
      let last = 0;
      const onProgress = (progress: Progress) => {
        // Plenty for a progress bar, and keeps very fast commands from flooding the connection.
        const now = Date.now();
        if (now - last < 100 && progress.done < progress.total) return;
        last = now;
        send({ type: "progress", ...progress });
      };

      void withWorkspace(async (dir) => {
        const run = (args: string[]) => runWithProgress(args, { onProgress, signal: cancelled, tempDir: dir });
        const outcome = await work({ dir, run });
        if (cancelled.aborted) throw new JobCancelled();
        if ("data" in outcome) return { type: "done", data: outcome.data };
        const id = await keepFile(outcome.file, outcome.name);
        if (cancelled.aborted) {
          await discard(id);
          throw new JobCancelled();
        }
        return { type: "done", file: id, name: outcome.name, summary: outcome.summary ?? "" };
      })
        .then((event) => send(event))
        .catch((error: unknown) => {
          if (error instanceof JobCancelled || cancelled.aborted) return;
          if (error instanceof DocToolsError) {
            send({ type: "error", message: rewrite(error.message) });
          } else {
            console.error(error);
            send({ type: "error", message: "Something went wrong on the server" });
          }
        })
        .finally(finish);
    },
    cancel() {
      closed = true;
      abort.abort();
    },
  });

  return new Response(stream, {
    headers: {
      "Content-Type": "application/x-ndjson; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Accel-Buffering": "no",
    },
  });
}
