"use client";

import { useCallback, useEffect, useRef, useState } from "react";

/** Progress of a running job; `total` is 0 until the command reports its first step. */
export type JobState = {
  done: number;
  total: number;
  label: string;
  /** Seconds left, estimated from the pace so far (null until there is enough to go on). */
  secondsLeft: number | null;
};

export type JobResult = {
  /** Object URL of the finished file (revoked on the next run or when the screen closes). */
  blobUrl?: string;
  blob?: Blob;
  name?: string;
  summary: string;
  /** JSON results (e.g. the codes found, a plan). */
  data?: unknown;
};

type JobEvent =
  | { type: "progress"; done: number; total: number; label: string }
  | { type: "done"; file?: string; name?: string; summary?: string; data?: unknown }
  | { type: "error"; message: string };

const IDLE: JobState = { done: 0, total: 0, label: "", secondsLeft: null };

/**
 * Run a slow tool with a progress bar and Cancel (see lib/jobs.ts for the server side).
 *
 * `start(formData, url)` posts the form with stream=1 and resolves with a Response shaped like the
 * route's non-streaming answer (the file with its summary header, or JSON; a 400 with { error } on
 * failure), so screens keep their existing result handling. It resolves with null when cancelled.
 */
export function useJob() {
  const [running, setRunning] = useState(false);
  const [progress, setProgress] = useState<JobState>(IDLE);
  const [result, setResult] = useState<JobResult | null>(null);
  const controller = useRef<AbortController | null>(null);
  const url = useRef<string | null>(null);

  const revoke = () => {
    if (url.current) URL.revokeObjectURL(url.current);
    url.current = null;
  };

  useEffect(
    () => () => {
      controller.current?.abort();
      revoke();
    },
    [],
  );

  const cancel = useCallback(() => controller.current?.abort(), []);

  const start = useCallback(async (formData: FormData, endpoint: string): Promise<Response | null> => {
    controller.current?.abort();
    const abort = new AbortController();
    controller.current = abort;
    revoke();
    setResult(null);
    setProgress(IDLE);
    setRunning(true);

    // Pace: measured from the first progress line, since uploading and opening the file come before it.
    let first: { done: number; at: number } | null = null;
    let total = 0;
    const failed = (message: string) => Response.json({ error: message }, { status: 400 });

    try {
      const body = new FormData();
      formData.forEach((value, key) => body.append(key, value));
      body.set("stream", "1");
      const response = await fetch(endpoint, { method: "POST", body, signal: abort.signal });
      if (!response.ok || !response.body || !response.headers.get("Content-Type")?.includes("ndjson")) {
        return response; // validation errors come back as plain 400 JSON
      }

      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += value;
        const lines = buffer.split("\n");
        buffer = lines.pop() ?? "";
        for (const line of lines) {
          if (!line.trim()) continue;
          const event = JSON.parse(line) as JobEvent;
          if (event.type === "progress") {
            const now = performance.now();
            // A new phase (other total) or a restart: measure the pace afresh.
            if (event.total !== total || !first || event.done < first.done) {
              first = { done: event.done, at: now };
              total = event.total;
            }
            const steps = event.done - first.done;
            const seconds = (now - first.at) / 1000;
            const secondsLeft = steps >= 2 && seconds > 1 ? ((event.total - event.done) * seconds) / steps : null;
            setProgress({ done: event.done, total: event.total, label: event.label, secondsLeft });
          } else if (event.type === "error") {
            return failed(event.message);
          } else if (event.type === "done") {
            if (event.file) {
              const file = await fetch(`/api/jobs/${event.file}`, { signal: abort.signal });
              if (!file.ok) return file;
              const blob = await file.blob();
              url.current = URL.createObjectURL(blob);
              const summary = event.summary ?? "";
              setResult({ blobUrl: url.current, blob, name: event.name, summary });
              return new Response(blob, {
                headers: {
                  "Content-Type": blob.type || "application/octet-stream",
                  "Content-Disposition": `attachment; filename*=UTF-8''${encodeURIComponent(event.name ?? "download")}`,
                  "X-Doctools-Summary": encodeURIComponent(summary),
                },
              });
            }
            setResult({ summary: "", data: event.data });
            return Response.json(event.data ?? null);
          }
        }
      }
      return failed("The server stopped before the work was done");
    } catch (error) {
      if (abort.signal.aborted) return null;
      return failed((error as Error).message || "Could not reach the server");
    } finally {
      if (controller.current === abort) {
        controller.current = null;
        setRunning(false);
        setProgress(IDLE);
      }
    }
  }, []);

  return { running, progress, result, start, cancel };
}

export type Job = ReturnType<typeof useJob>;
