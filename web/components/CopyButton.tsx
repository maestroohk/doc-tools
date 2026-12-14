"use client";

import { useEffect, useRef, useState } from "react";
import styles from "./CopyButton.module.css";

/**
 * Put text on the clipboard. Uses the Clipboard API where the page is a secure context, and falls back
 * to a hidden textarea + execCommand("copy") elsewhere (e.g. the app opened over the LAN by IP).
 */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // fall through to the fallback
  }
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  Object.assign(area.style, { position: "fixed", top: "0", left: "0", width: "1px", height: "1px", opacity: "0" });
  const active = document.activeElement as HTMLElement | null;
  document.body.appendChild(area);
  area.select();
  let copied = false;
  try {
    copied = document.execCommand("copy");
  } catch {
    copied = false;
  } finally {
    document.body.removeChild(area);
    active?.focus?.();
  }
  return copied;
}

type Props = {
  /** The text, or a function that builds it when clicked. */
  text: string | (() => string);
  label?: string;
  /** Accessible name when the visible label is short (e.g. "Copy paragraph"). */
  ariaLabel?: string;
  title?: string;
  /** link = underlined text button; small = compact outlined button. */
  variant?: "link" | "small";
  className?: string;
};

/** A copy button that says "Copied" for two seconds (announced to screen readers). */
export default function CopyButton({ text, label = "Copy", ariaLabel, title, variant = "link", className }: Props) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const timer = useRef<number | undefined>(undefined);

  useEffect(() => () => window.clearTimeout(timer.current), []);

  async function copy() {
    const ok = await copyText(typeof text === "function" ? text() : text);
    setState(ok ? "copied" : "failed");
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setState("idle"), 2000);
  }

  const shown = state === "copied" ? "Copied" : state === "failed" ? "Copy failed" : label;
  return (
    <>
      <button
        type="button"
        className={`${variant === "small" ? styles.small : styles.link}${state === "copied" ? ` ${styles.done}` : ""}${className ? ` ${className}` : ""}`}
        onClick={copy}
        title={title}
        aria-label={ariaLabel}
      >
        {shown}
      </button>
      <span className={styles.live} aria-live="polite">
        {state === "copied" ? "Copied to the clipboard" : state === "failed" ? "Could not copy to the clipboard" : ""}
      </span>
    </>
  );
}
