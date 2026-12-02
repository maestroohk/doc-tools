import { execFile } from "node:child_process";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { promisify } from "node:util";

const run = promisify(execFile);

const repoRoot = resolve(process.env.DOCTOOLS_ROOT ?? join(process.cwd(), ".."));
const python = process.env.DOCTOOLS_PYTHON ?? "python";

export class DocToolsError extends Error {}

export async function doctools(args: string[]): Promise<string> {
  try {
    const { stdout } = await run(python, ["-m", "doctools", ...args], {
      cwd: repoRoot,
      env: { ...process.env, PYTHONPATH: repoRoot, PYTHONIOENCODING: "utf-8" },
      maxBuffer: 64 * 1024 * 1024,
      windowsHide: true,
    });
    return stdout;
  } catch (error) {
    const stderr = (error as { stderr?: string }).stderr?.trim() ?? "";
    const message = stderr.split(/\r?\n/).filter(Boolean).pop()?.replace(/^Error:\s*/, "");
    throw new DocToolsError(message || "doctools failed to run");
  }
}

export async function withWorkspace<T>(work: (dir: string) => Promise<T>): Promise<T> {
  const dir = await mkdtemp(join(tmpdir(), "doctools-"));
  try {
    return await work(dir);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
}

export async function saveUpload(dir: string, file: File, name: string): Promise<string> {
  const path = join(dir, name);
  await writeFile(path, Buffer.from(await file.arrayBuffer()));
  return path;
}
