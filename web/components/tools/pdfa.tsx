"use client";

import { useEffect, useState } from "react";
import { usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import styles from "./pdfa.module.css";

type Engine = { available: boolean; version?: string; error?: string } | null;
type Check = { passed: boolean; items: { ok: boolean; message: string }[] };
type Level = "1b" | "2b" | "3b";

const LEVELS: { value: Level; label: string; help: string }[] = [
  { value: "2b", label: "PDF/A-2b", help: "The usual choice. Accepted by almost every court, archive and filing portal." },
  { value: "1b", label: "PDF/A-1b", help: "The oldest, strictest level. Use it only when a portal asks for PDF/A-1." },
  { value: "3b", label: "PDF/A-3b", help: "Like 2b, but may also carry attached files of any type." },
];

/** Converts a PDF to PDF/A with Ghostscript and shows a short self-check of the result. */
export default function PdfaTool() {
  const [engine, setEngine] = useState<Engine>(null);
  const [level, setLevel] = useState<Level>("2b");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ url: string; name: string; check: Check | null } | null>(null);
  const preview = usePdfPreview(() => setResult(null));
  const { file, total, password, setStatus } = preview;

  useEffect(() => {
    fetch("/api/pdf/pdfa")
      .then((r) => r.json())
      .then((data: Engine) => setEngine(data))
      .catch(() => setEngine({ available: false, error: "Could not reach the server" }));
  }, []);

  useEffect(() => () => void (result && URL.revokeObjectURL(result.url)), [result]);

  async function convert() {
    if (!file) return;
    setBusy(true);
    setResult(null);
    setStatus({ kind: "info", text: `Converting to PDF/A-${level}…` });
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("level", level);
      if (password) form.append("password", password);
      const response = await fetch("/api/pdf/pdfa", { method: "POST", body: form });
      if (!response.ok) {
        const { error } = await response.json().catch(() => ({ error: response.statusText }));
        throw new Error(error);
      }
      let check: Check | null = null;
      try {
        check = JSON.parse(decodeURIComponent(response.headers.get("X-Doctools-Summary") ?? "")) as Check;
      } catch {
        check = null;
      }
      const name = `${file.name.replace(/\.pdf$/i, "")}-pdfa.pdf`;
      const url = URL.createObjectURL(await response.blob());
      setResult({ url, name, check });
      Object.assign(document.createElement("a"), { href: url, download: name }).click();
      const warnings = check ? check.items.filter((item) => !item.ok).length : 0;
      setStatus({
        kind: "ok",
        text: `Saved ${name}${warnings ? ` (${warnings} warning${warnings === 1 ? "" : "s"}, see below)` : ""}`,
      });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  if (engine && !engine.available) {
    return (
      <section className="picker">
        <div className="notice">
          <strong>Ghostscript not found.</strong>
          <p>{engine.error}</p>
          <p>Install it once, then reload this page:</p>
          <pre>winget install ArtifexSoftware.GhostScript</pre>
        </div>
      </section>
    );
  }

  const chosen = LEVELS.find((item) => item.value === level)!;

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <>
          <div className="toolbar">
            <label className="spec">
              Level
              <select value={level} onChange={(event) => setLevel(event.target.value as Level)}>
                {LEVELS.map((item) => (
                  <option key={item.value} value={item.value}>
                    {item.label}
                  </option>
                ))}
              </select>
            </label>
            <span className="summary">{chosen.help}</span>
            <button className="primary" disabled={busy || !engine} onClick={convert}>
              {busy ? "Converting…" : "Convert"}
            </button>
          </div>

          {result && (
            <div className={styles.result}>
              <div className={styles.head}>
                <strong>
                  {result.check?.passed ? "All checks passed" : result.check ? "Converted, with warnings" : "Converted"}
                </strong>
                <a href={result.url} download={result.name}>
                  Download again
                </a>
              </div>
              {result.check && (
                <ul className={styles.checks}>
                  {result.check.items.map((item, i) => (
                    <li key={i} className={item.ok ? styles.ok : styles.warn}>
                      <span className={styles.mark}>{item.ok ? "Pass" : "Warning"}</span>
                      {item.message}
                    </li>
                  ))}
                </ul>
              )}
              <p className={styles.note}>
                This is a quick self-check, not a full validator. For a formal report, open the file in veraPDF.
              </p>
            </div>
          )}
        </>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
