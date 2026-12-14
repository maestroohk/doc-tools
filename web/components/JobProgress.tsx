"use client";

import type { Job } from "@/lib/useJob";
import styles from "./JobProgress.module.css";

function timeLeft(seconds: number): string {
  if (seconds < 5) return "a few seconds left";
  if (seconds < 60) return `about ${Math.round(seconds / 5) * 5} s left`;
  const minutes = Math.round(seconds / 60);
  return `about ${minutes} min left`;
}

/**
 * Thin progress bar with "Reading page 3 of 10 · about 20 s left", the percentage and Cancel.
 * Shows a moving (indeterminate) bar until the command reports its first step.
 */
export default function JobProgress({ job, starting = "Starting…" }: { job: Job; starting?: string }) {
  if (!job.running) return null;
  const { done, total, label, secondsLeft } = job.progress;
  const known = total > 0;
  const percent = known ? Math.min(100, Math.round((done / total) * 100)) : 0;
  const text = known ? label || `Step ${Math.min(done + 1, total)} of ${total}` : starting;

  return (
    <div className={styles.job}>
      <div className={styles.head}>
        <span className={styles.label} aria-live="polite">
          {text}
          {known && secondsLeft !== null ? ` · ${timeLeft(secondsLeft)}` : ""}
        </span>
        {known && <span className={styles.meta}>{percent}%</span>}
        <button type="button" className={styles.cancel} onClick={job.cancel}>
          Cancel
        </button>
      </div>
      <div
        className={styles.track}
        role="progressbar"
        aria-label="Progress"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={known ? percent : undefined}
        aria-valuetext={known ? `${percent}%` : starting}
      >
        {known ? <div className={styles.bar} style={{ width: `${percent}%` }} /> : <div className={styles.indeterminate} />}
      </div>
    </div>
  );
}
