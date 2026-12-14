import { execFile, spawn } from "node:child_process";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { promisify } from "node:util";

const run = promisify(execFile);

const repoRoot = resolve(process.env.DOCTOOLS_ROOT ?? join(process.cwd(), ".."));
const python = process.env.DOCTOOLS_PYTHON ?? "python";

export class DocToolsError extends Error {}

/** Thrown by runWithProgress when its AbortSignal fires (the user cancelled); the process tree is gone. */
export class JobCancelled extends Error {
  constructor() {
    super("Cancelled");
    this.name = "AbortError";
  }
}

/** The line a command prints last on failure ("Error: …"), without the progress lines. */
function errorMessage(stderr: string): string | undefined {
  return stderr
    .split(/\r?\n/)
    .filter((line) => line.trim() && !line.startsWith(PROGRESS_PREFIX))
    .pop()
    ?.trim()
    .replace(/^Error:\s*/, "");
}

export async function doctools(args: string[]): Promise<string> {
  try {
    const { stdout } = await run(python, ["-m", "doctools", ...args], {
      cwd: repoRoot,
      env: { ...process.env, PYTHONPATH: repoRoot, PYTHONIOENCODING: "utf-8", DOCTOOLS_PROGRESS: "0" },
      maxBuffer: 64 * 1024 * 1024,
      windowsHide: true,
    });
    return stdout;
  } catch (error) {
    const stderr = (error as { stderr?: string }).stderr ?? "";
    throw new DocToolsError(errorMessage(stderr) || "doctools failed to run");
  }
}

export const PROGRESS_PREFIX = "@@progress ";

export type Progress = { done: number; total: number; label: string };

export type RunOptions = {
  /** Called for every `@@progress {...}` line the command prints. */
  onProgress?: (progress: Progress) => void;
  /** Aborting kills the command and everything it started (e.g. Tesseract); the promise rejects with JobCancelled. */
  signal?: AbortSignal;
  /** Folder for the command's temporary files (normally the request's workspace, so a cancel leaves nothing behind). */
  tempDir?: string;
};

/** Kill a process and all its children. On Windows a plain kill would leave Tesseract / Ghostscript running. */
function killTree(pid: number) {
  if (process.platform === "win32") {
    execFile("taskkill", ["/T", "/F", "/PID", String(pid)], { windowsHide: true }, () => {});
  } else {
    // doctools catches SIGTERM, stops its children and cleans up; SIGKILL if it does not exit soon.
    try {
      process.kill(pid, "SIGTERM");
    } catch {
      return;
    }
    setTimeout(() => {
      try {
        process.kill(pid, "SIGKILL");
      } catch {
        // already gone
      }
    }, 5000).unref();
  }
}

/**
 * Like doctools(), but streams progress: spawns the command, parses its `@@progress` lines and
 * reports them through onProgress. Resolves with stdout; settles only once the process has exited,
 * so the caller can safely delete the workspace afterwards.
 */
export function runWithProgress(args: string[], options: RunOptions = {}): Promise<string> {
  const { onProgress, signal, tempDir } = options;
  return new Promise((resolvePromise, reject) => {
    if (signal?.aborted) {
      reject(new JobCancelled());
      return;
    }
    const temp = tempDir ? { TMP: tempDir, TEMP: tempDir, TMPDIR: tempDir } : {};
    const child = spawn(python, ["-m", "doctools", ...args], {
      cwd: repoRoot,
      env: { ...process.env, PYTHONPATH: repoRoot, PYTHONIOENCODING: "utf-8", DOCTOOLS_PROGRESS: "1", ...temp },
      windowsHide: true,
      stdio: ["ignore", "pipe", "pipe"],
    });
    const stdout: Buffer[] = [];
    let stdoutSize = 0;
    let stderr = "";
    let pending = "";
    let cancelled = false;

    const onAbort = () => {
      cancelled = true;
      if (child.pid !== undefined && child.exitCode === null) killTree(child.pid);
    };
    signal?.addEventListener("abort", onAbort, { once: true });

    child.stdout.on("data", (chunk: Buffer) => {
      stdoutSize += chunk.length;
      if (stdoutSize <= 64 * 1024 * 1024) stdout.push(chunk);
    });
    child.stderr.setEncoding("utf-8");
    child.stderr.on("data", (chunk: string) => {
      pending += chunk;
      const lines = pending.split(/\r?\n/);
      pending = lines.pop() ?? "";
      for (const line of lines) {
        if (line.startsWith(PROGRESS_PREFIX)) {
          try {
            const data = JSON.parse(line.slice(PROGRESS_PREFIX.length)) as Partial<Progress>;
            if (typeof data.done === "number" && typeof data.total === "number") {
              onProgress?.({ done: data.done, total: data.total, label: String(data.label ?? "") });
            }
          } catch {
            // a garbled progress line is not worth failing the job for
          }
        } else if (stderr.length < 1024 * 1024) {
          stderr += line + "\n";
        }
      }
    });

    child.on("error", (error) => {
      signal?.removeEventListener("abort", onAbort);
      reject(cancelled ? new JobCancelled() : new DocToolsError(`doctools failed to run: ${error.message}`));
    });
    child.on("close", (code) => {
      signal?.removeEventListener("abort", onAbort);
      if (cancelled) reject(new JobCancelled());
      else if (code === 0) resolvePromise(Buffer.concat(stdout).toString("utf-8"));
      else reject(new DocToolsError(errorMessage(stderr + pending) || "doctools failed to run"));
    });
  });
}

export async function withWorkspace<T>(work: (dir: string) => Promise<T>): Promise<T> {
  const dir = await mkdtemp(join(tmpdir(), "doctools-"));
  try {
    return await work(dir);
  } finally {
    // Retries: on Windows a just-killed process can hold a file for a moment after a cancel.
    await rm(dir, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  }
}

export async function saveUpload(dir: string, file: File, name: string): Promise<string> {
  const path = join(dir, name);
  await writeFile(path, Buffer.from(await file.arrayBuffer()));
  return path;
}
