"use client";

import { useEffect, useState } from "react";
import { download, usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import styles from "./permissions.module.css";

type Current = { encrypted: boolean; needs_password: boolean; restricted: string[] } | null;

const RESTRICTIONS: { name: string; label: string }[] = [
  { name: "print", label: "Block printing" },
  { name: "high_quality_print", label: "Allow only low-quality printing" },
  { name: "copy", label: "Block copying text and images" },
  { name: "edit", label: "Block editing and changing pages" },
  { name: "annotate", label: "Block adding comments" },
  { name: "forms", label: "Block filling in forms (also blocks comments)" },
];

/** 20 random characters from an alphabet without look-alikes (0/O, 1/l/I). */
function randomPassword(length = 20): string {
  const alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789-_!@#%+=";
  const values = crypto.getRandomValues(new Uint32Array(length));
  return Array.from(values, (v) => alphabet[v % alphabet.length]).join("");
}

/** Restrict printing, copying and editing with an owner password (AES-256). */
export default function PermissionsTool() {
  const preview = usePdfPreview();
  const { file, total, password, setStatus } = preview;
  const [current, setCurrent] = useState<Current>(null);
  const [restrict, setRestrict] = useState<Set<string>>(new Set(["print", "copy", "edit"]));
  const [owner, setOwner] = useState("");
  const [user, setUser] = useState("");
  const [generated, setGenerated] = useState("");
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);

  // Read the file's current restrictions once it has opened.
  useEffect(() => {
    setCurrent(null);
    setGenerated("");
    if (!file || !total) return;
    let cancelled = false;
    const form = new FormData();
    form.append("file", file);
    form.append("action", "show");
    if (password) form.append("password", password);
    fetch("/api/pdf/permissions", { method: "POST", body: form })
      .then((r) => (r.ok ? r.json() : null))
      .then((data: Current) => !cancelled && setCurrent(data))
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [file, total]);

  function toggle(name: string, on: boolean) {
    const next = new Set(restrict);
    if (on) next.add(name);
    else next.delete(name);
    setRestrict(next);
  }

  function generate() {
    const value = randomPassword();
    setOwner(value);
    setGenerated(value);
    setCopied(false);
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(generated);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }

  const sameAsOwner = user !== "" && user === owner;
  const chosen = RESTRICTIONS.filter((r) => restrict.has(r.name) && !(r.name === "high_quality_print" && restrict.has("print")));

  async function apply() {
    if (!file || !owner || !chosen.length || sameAsOwner) return;
    setBusy(true);
    setStatus({ kind: "info", text: "Applying restrictions…" });
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("action", "apply");
      form.append("restrict", chosen.map((r) => r.name).join(","));
      form.append("ownerPassword", owner);
      if (user) form.append("userPassword", user);
      if (password) form.append("password", password);
      const response = await fetch("/api/pdf/permissions", { method: "POST", body: form });
      const name = `${file.name.replace(/\.pdf$/i, "")}-restricted.pdf`;
      await download(response, name);
      const note = user
        ? "It needs the open password to view."
        : "It opens without a password; viewers honour the restrictions, but they are not enforced by encryption.";
      setStatus({ kind: "ok", text: `Saved ${name}. ${note}` });
      setGenerated("");
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {total > 0 && (
        <>
          {current && (
            <div className={styles.panel}>
              <h3>Current restrictions</h3>
              {current.restricted.length ? (
                <ul className={styles.current}>
                  {current.restricted.map((label) => (
                    <li key={label}>{label}</li>
                  ))}
                </ul>
              ) : (
                <p>None. Everything is allowed.</p>
              )}
            </div>
          )}

          <form
            className={styles.panel}
            onSubmit={(event) => {
              event.preventDefault();
              void apply();
            }}
          >
            <h3>Restrictions</h3>
            <div className={styles.checks}>
              {RESTRICTIONS.map((r) => {
                const implied = r.name === "high_quality_print" && restrict.has("print");
                return (
                  <label key={r.name}>
                    <input
                      type="checkbox"
                      checked={restrict.has(r.name) || implied}
                      disabled={implied}
                      onChange={(event) => toggle(r.name, event.target.checked)}
                    />
                    {r.label}
                  </label>
                );
              })}
            </div>

            <label className={styles.field}>
              Owner password (needed to change the restrictions later)
              <input
                type="password"
                value={owner}
                autoComplete="new-password"
                onChange={(event) => {
                  setOwner(event.target.value);
                  setGenerated("");
                }}
              />
            </label>
            <div className={styles.row}>
              <button type="button" className="link-button" onClick={generate}>
                Generate a random password
              </button>
            </div>
            {generated && (
              <div className={styles.generated}>
                <code>{generated}</code>
                <button type="button" className="link-button" onClick={() => void copy()}>
                  {copied ? "Copied" : "Copy"}
                </button>
                <span className={styles.hint}>Shown only once. Save it somewhere safe.</span>
              </div>
            )}

            <label className={styles.field}>
              Open password (optional)
              <input
                type="password"
                value={user}
                autoComplete="new-password"
                onChange={(event) => setUser(event.target.value)}
              />
            </label>
            {sameAsOwner && <span className={styles.mismatch}>Use a different password from the owner password</span>}
            <p className={styles.hint}>
              {user
                ? "The file will need the open password to view, and is encrypted with AES-256."
                : "Without an open password the file opens normally. Viewers honour the restrictions, but they are not enforced by encryption."}
            </p>

            <div className={styles.row}>
              <button className="primary" type="submit" disabled={busy || !owner || !chosen.length || sameAsOwner}>
                {busy ? "Applying…" : "Apply"}
              </button>
            </div>
          </form>
        </>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
