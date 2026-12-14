"use client";

import { useState } from "react";
import { download, usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";
import styles from "./password.module.css";

/** A rough strength hint from length and character variety (no dictionary checks). */
function strength(password: string): { label: string; detail: string } {
  if (!password) return { label: "", detail: "" };
  const kinds = [/[a-z]/, /[A-Z]/, /\d/, /[^A-Za-z0-9]/].filter((re) => re.test(password)).length;
  if (password.length < 8) return { label: "Too short", detail: "Use at least 8 characters; 12 or more is better." };
  let score = kinds >= 3 ? 1 : 0;
  if (password.length >= 12) score++;
  if (password.length >= 16) score++;
  const label = ["Weak", "Fair", "Good", "Strong"][score];
  const detail =
    score === 3
      ? "Long and varied."
      : password.length < 12
        ? "Longer is stronger: aim for 12 or more characters."
        : kinds < 3
          ? "Mix upper and lower case, numbers and symbols, or make it longer."
          : "A few more characters would make it stronger.";
  return { label, detail };
}

/** Add a password to a PDF, or save an unlocked copy of a password-protected one. */
export default function PasswordTool() {
  const preview = usePdfPreview(() => {
    setNewPassword("");
    setConfirm("");
  });
  const { file, total, password, needsPassword, setStatus } = preview;
  const [newPassword, setNewPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [visible, setVisible] = useState(false);
  const [busy, setBusy] = useState(false);

  // The file was opened with the password typed into the prompt, so it is locked.
  const locked = total > 0 && password !== "";
  const hint = strength(newPassword);
  const mismatch = confirm !== "" && confirm !== newPassword;

  async function send(action: "protect" | "unlock") {
    if (!file) return;
    setBusy(true);
    setStatus({ kind: "info", text: action === "protect" ? "Adding the password…" : "Removing the password…" });
    try {
      const form = new FormData();
      form.append("file", file);
      form.append("action", action);
      if (action === "unlock") form.append("password", password);
      else form.append("newPassword", newPassword);
      const name = `${file.name.replace(/\.pdf$/i, "")}-${action === "protect" ? "protected" : "unlocked"}.pdf`;
      await download(await fetch("/api/pdf/password", { method: "POST", body: form }), name);
      setStatus({
        kind: "ok",
        text: action === "protect" ? `Saved ${name}. Keep the password safe: it cannot be recovered.` : `Saved ${name} (no password).`,
      });
      if (action === "protect") {
        setNewPassword("");
        setConfirm("");
      }
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {needsPassword && file && <p className={styles.hint}>Enter the password to open the file, then save an unlocked copy.</p>}

      {locked && (
        <div className={styles.panel}>
          <h3>This PDF is password protected</h3>
          <p>Save a copy that opens without a password. The original file is not changed.</p>
          <div className={styles.row}>
            <button className="primary" disabled={busy} onClick={() => void send("unlock")}>
              {busy ? "Saving…" : "Save an unlocked copy"}
            </button>
          </div>
        </div>
      )}

      {total > 0 && !locked && (
        <form
          className={styles.panel}
          onSubmit={(event) => {
            event.preventDefault();
            if (newPassword && !mismatch && confirm === newPassword) void send("protect");
          }}
        >
          <h3>Add a password</h3>
          <p>Anyone opening the copy will need this password. It is encrypted with AES-256.</p>
          <label className={styles.field}>
            New password
            <input
              type={visible ? "text" : "password"}
              value={newPassword}
              autoComplete="new-password"
              onChange={(event) => setNewPassword(event.target.value)}
              autoFocus
            />
          </label>
          {hint.label && (
            <span className={styles.hint}>
              {hint.label}. {hint.detail}
            </span>
          )}
          <label className={styles.field}>
            Confirm password
            <input
              type={visible ? "text" : "password"}
              value={confirm}
              autoComplete="new-password"
              onChange={(event) => setConfirm(event.target.value)}
            />
          </label>
          {mismatch && <span className={styles.mismatch}>The passwords do not match</span>}
          <div className={styles.row}>
            <label className="spec">
              <input type="checkbox" checked={visible} onChange={(event) => setVisible(event.target.checked)} />
              Show passwords
            </label>
            <button
              className="primary"
              type="submit"
              disabled={busy || !newPassword || confirm !== newPassword || newPassword.length > 127}
            >
              {busy ? "Saving…" : "Add password"}
            </button>
          </div>
        </form>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
