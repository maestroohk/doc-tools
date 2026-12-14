"use client";

import { useEffect, useState } from "react";
import MultiFileDropzone from "@/components/MultiFileDropzone";
import CopyButton from "@/components/CopyButton";
import styles from "./OcrExport.module.css";

type Output = "pdf" | "docx" | "md" | "txt";
type Images = "none" | "figures" | "pages";
type Word = [string, number | null];
type PreviewBlock = {
  type: "heading" | "paragraph" | "list" | "table" | "figure";
  level: number | null;
  text: string;
  box: number[];
  words?: Word[];
  ordered?: boolean;
  number?: number | null;
};
type PreviewPage = { page: number; ocr: boolean; confidence: number | null; words: number; blocks: PreviewBlock[] };
type Preview = { title: string; pages: PreviewPage[]; words: number; ocrPages: number[]; confidence: number | null };
type Result = { url: string; name: string; summary: string; preview: Preview | null; format: Exclude<Output, "pdf"> };

const OUTPUTS: { value: Output; label: string; title: string }[] = [
  { value: "pdf", label: "Searchable PDF", title: "The same PDF with an invisible text layer (use Make searchable above)" },
  { value: "docx", label: "Word (.docx)", title: "An editable Word document with headings, paragraphs and lists" },
  { value: "md", label: "Markdown (.md)", title: "Headings, paragraphs and lists as Markdown" },
  { value: "txt", label: "Plain text (.txt)", title: "Just the text, a blank line between paragraphs" },
];

const IMAGE_OPTIONS: { value: Images; label: string; title: string }[] = [
  { value: "none", label: "Text only", title: "No pictures in the result" },
  { value: "figures", label: "Pictures from the page", title: "Photos and drawings are cut out and placed with the text" },
  { value: "pages", label: "Whole pages", title: "Each page image is added after its text, to check the result against" },
];

const IMAGE_EXT = /\.(png|jpe?g|tiff?|bmp|webp|gif)$/i;
const LOW_CONFIDENCE = 60;

type Props = {
  /** The PDF chosen in the parent screen (OCR tool). Not used in standalone mode. */
  file?: File | null;
  password?: string;
  lang?: string;
  /** Page spec chosen in the parent, e.g. "1-3,5". */
  pages?: string;
  /** Own dropzone (PDF or images), language and pages; no "Searchable PDF" choice. */
  standalone?: boolean;
};

function escapeMarkdown(text: string): string {
  const escaped = text.replace(/([\\`*_])/g, "\\$1");
  return /^(#|>|[-+*]\s|\d+[.)]\s|=+$|-{3,}$)/.test(escaped) ? `\\${escaped}` : escaped;
}

function blockLine(block: PreviewBlock, markdown: boolean): string | null {
  if (block.type === "figure") return null;
  const text = markdown ? escapeMarkdown(block.text) : block.text;
  if (block.type === "heading") return markdown ? `${"#".repeat((block.level ?? 0) + 1)} ${text}` : text;
  if (block.type === "list") return block.ordered ? `${block.number ?? 1}. ${text}` : `- ${text}`;
  return text;
}

function pageText(page: PreviewPage, markdown: boolean): string {
  let out = "";
  let previous: PreviewBlock | null = null;
  for (const block of page.blocks) {
    const line = blockLine(block, markdown);
    if (line === null) continue;
    if (out) {
      const sameList = block.type === "list" && previous?.type === "list" && previous.ordered === block.ordered;
      out += sameList ? "\n" : "\n\n";
    }
    out += line;
    previous = block;
  }
  return out;
}

function allText(preview: Preview, markdown: boolean): string {
  const pages = preview.pages.map((page) => pageText(page, markdown)).filter(Boolean);
  return pages.join(markdown ? "\n\n---\n\n" : "\n\n") + "\n";
}

function base64Blob(data: string, type: string): Blob {
  const binary = atob(data);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return new Blob([bytes], { type });
}

/** Text of a block with words Tesseract was unsure of underlined (the title shows the confidence). */
function Words({ block }: { block: PreviewBlock }) {
  if (!block.words?.length) return <>{block.text}</>;
  return (
    <>
      {block.words.map(([word, conf], index) => (
        <span key={index}>
          {index > 0 && " "}
          {conf !== null && conf < LOW_CONFIDENCE ? (
            <span className={styles.low} title={`Confidence ${conf}%`}>
              {word}
            </span>
          ) : (
            word
          )}
        </span>
      ))}
    </>
  );
}

function BlockView({ block }: { block: PreviewBlock }) {
  if (block.type === "figure") return <p className={styles.figure}>Picture</p>;
  const kind = block.type === "heading" ? (block.level === 0 ? "title" : "heading") : block.type === "list" ? "list item" : "paragraph";
  const body =
    block.type === "heading" ? (
      <p className={block.level === 0 ? styles.title : block.level === 1 ? styles.h1 : styles.h2} role="heading" aria-level={(block.level ?? 0) + 2}>
        <Words block={block} />
      </p>
    ) : block.type === "list" ? (
      <p className={styles.item}>
        <span className={styles.marker} aria-hidden>
          {block.ordered ? `${block.number ?? 1}.` : "•"}
        </span>
        <span>
          <Words block={block} />
        </span>
      </p>
    ) : (
      <p className={styles.paragraph}>
        <Words block={block} />
      </p>
    );
  return (
    <div className={styles.block}>
      {body}
      <span className={styles.blockCopy}>
        <CopyButton text={block.text} variant="small" ariaLabel={`Copy ${kind}`} />
      </span>
    </div>
  );
}

/** "Get the text as…": OCR to Word, Markdown or plain text, with a copyable preview of the recognised text. */
export default function OcrExport({ file = null, password = "", lang, pages = "", standalone = false }: Props) {
  const [output, setOutput] = useState<Output>(standalone ? "docx" : "pdf");
  const [images, setImages] = useState<Images>("none");
  const [pageBreaks, setPageBreaks] = useState(true);
  const [ownFiles, setOwnFiles] = useState<File[]>([]);
  const [ownPassword, setOwnPassword] = useState("");
  const [needsPassword, setNeedsPassword] = useState(false);
  const [ownPages, setOwnPages] = useState("");
  const [ownLang, setOwnLang] = useState("eng");
  const [languages, setLanguages] = useState<string[] | null>(null);
  const [engineError, setEngineError] = useState("");
  const [busy, setBusy] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [status, setStatus] = useState<{ kind: "info" | "error" | "ok"; text: string } | null>(null);
  const [result, setResult] = useState<Result | null>(null);

  const usingOwn = ownFiles.length > 0;
  const sources: File[] = usingOwn ? ownFiles : file ? [file] : [];
  const isPdf = sources.length === 1 && /\.pdf$/i.test(sources[0].name);
  const choices = OUTPUTS.filter((o) => o.value !== "pdf" || (!standalone && !usingOwn && file));
  const effectiveOutput: Output = output === "pdf" && !choices.some((c) => c.value === "pdf") ? "docx" : output;

  useEffect(() => {
    if (!standalone) return;
    fetch("/api/pdf/ocr")
      .then((r) => r.json())
      .then((data: { available: boolean; languages: string[]; error?: string }) => {
        setLanguages(data.languages);
        if (!data.available) setEngineError(data.error ?? "Tesseract OCR is not installed");
        else if (data.languages.length && !data.languages.includes("eng")) setOwnLang(data.languages[0]);
      })
      .catch(() => setEngineError("Could not reach the server"));
  }, [standalone]);

  useEffect(() => {
    if (!busy) return;
    const start = Date.now();
    const timer = setInterval(() => setElapsed(Math.round((Date.now() - start) / 1000)), 500);
    return () => clearInterval(timer);
  }, [busy]);

  useEffect(() => () => void (result && URL.revokeObjectURL(result.url)), [result]);

  // A new parent PDF means the old preview no longer applies.
  useEffect(() => {
    setResult(null);
    setStatus(null);
  }, [file]);

  function onFiles(list: FileList) {
    const picked = Array.from(list);
    const pdfs = picked.filter((f) => /\.pdf$/i.test(f.name));
    const pictures = picked.filter((f) => IMAGE_EXT.test(f.name) || f.type.startsWith("image/"));
    setResult(null);
    setNeedsPassword(false);
    setOwnPassword("");
    if (standalone && pdfs.length) {
      if (pdfs.length > 1 || pictures.length) {
        setStatus({ kind: "error", text: "Choose one PDF, or one or more images (not both)" });
        return;
      }
      setOwnFiles(pdfs);
      setStatus(null);
      return;
    }
    const skipped = picked.filter((f) => !pictures.includes(f)).map((f) => f.name);
    // Images add up (pages in the order dropped), unless a PDF was loaded before.
    setOwnFiles((current) => [...current.filter((f) => !/\.pdf$/i.test(f.name)), ...pictures]);
    setStatus(skipped.length ? { kind: "error", text: `Skipped (not images): ${skipped.join(", ")}` } : null);
  }

  async function convert() {
    if (!sources.length || effectiveOutput === "pdf") return;
    setBusy(true);
    setElapsed(0);
    setResult(null);
    const count = isPdf ? "the PDF" : `${sources.length} image${sources.length === 1 ? "" : "s"}`;
    setStatus({ kind: "info", text: `Reading text in ${count}…` });
    try {
      const form = new FormData();
      sources.forEach((f) => form.append("files", f));
      form.append("format", effectiveOutput);
      form.append("lang", standalone ? ownLang : (lang ?? "eng"));
      const pageSpec = standalone || usingOwn ? ownPages.trim() : pages;
      if (pageSpec) form.append("pages", pageSpec);
      form.append("images", images);
      form.append("pageBreaks", String(pageBreaks));
      form.append("preview", "true");
      const pw = usingOwn ? ownPassword : password;
      if (isPdf && pw) form.append("password", pw);
      const response = await fetch("/api/pdf/ocr-export", { method: "POST", body: form });
      const data = await response.json().catch(() => ({ error: response.statusText }));
      if (!response.ok) {
        const message = String(data.error ?? response.statusText);
        if (isPdf && usingOwn && /password/i.test(message)) setNeedsPassword(true);
        throw new Error(message);
      }
      const url = URL.createObjectURL(base64Blob(data.data, data.type));
      setResult({ url, name: data.name, summary: data.summary, preview: data.preview, format: effectiveOutput });
      setStatus({ kind: "ok", text: `Ready: ${data.name}${data.summary ? ` (${data.summary})` : ""}` });
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  function save() {
    if (!result) return;
    Object.assign(document.createElement("a"), { href: result.url, download: result.name }).click();
  }

  const extension = result ? result.name.slice(result.name.lastIndexOf(".")) : "";
  const engineMissing = standalone && engineError;

  return (
    <div className={standalone ? styles.standalone : styles.panel}>
      {!standalone && (
        <h2 className={styles.heading}>{file || usingOwn ? "Get the text as…" : "Photos or images of pages?"}</h2>
      )}
      {!standalone && !file && !usingOwn && (
        <p className={styles.hint}>Drop them here to get the text as Word, Markdown or plain text.</p>
      )}

      {engineMissing && (
        <div className="notice">
          <strong>OCR engine not found.</strong>
          <p>{engineError}</p>
          <p>PDFs that already contain text still work. To read scans and photos, install it once and reload this page:</p>
          <pre>winget install UB-Mannheim.TesseractOCR</pre>
        </div>
      )}

      {(standalone || !file || usingOwn) && (
        <MultiFileDropzone
          onFiles={onFiles}
          accept={standalone ? "application/pdf,.pdf,image/*" : "image/*"}
          label={standalone ? (usingOwn ? "images" : "a PDF or images of pages") : "photos or images of pages"}
          compact={usingOwn && !isPdf}
        />
      )}
      {!standalone && file && !usingOwn && (
        <p className={styles.hint}>
          Or use photos or images of pages instead:{" "}
          <label className={styles.fileLink}>
            choose images
            <input
              type="file"
              accept="image/*"
              multiple
              hidden
              onChange={(event) => {
                if (event.target.files?.length) onFiles(event.target.files);
                event.target.value = "";
              }}
            />
          </label>
        </p>
      )}

      {usingOwn && (
        <p className={styles.files}>
          {isPdf ? <strong>{ownFiles[0].name}</strong> : <>{ownFiles.length} image{ownFiles.length === 1 ? "" : "s"}, one page each: {ownFiles.map((f) => f.name).join(", ")}</>}{" "}
          <button
            type="button"
            className="link-button"
            onClick={() => {
              setOwnFiles([]);
              setResult(null);
              setStatus(null);
              setNeedsPassword(false);
            }}
          >
            {isPdf ? "Remove" : "Clear"}
          </button>
        </p>
      )}

      {needsPassword && isPdf && usingOwn && (
        <form
          className="password"
          onSubmit={(event) => {
            event.preventDefault();
            void convert();
          }}
        >
          <label htmlFor="ocr-export-password">Password</label>
          <input id="ocr-export-password" type="password" value={ownPassword} onChange={(e) => setOwnPassword(e.target.value)} autoFocus />
          <button type="submit">Open</button>
        </form>
      )}

      {sources.length > 0 && (
        <>
          <div className="toolbar">
            <div className="segmented" role="radiogroup" aria-label="Output">
              {choices.map(({ value, label, title }) => (
                <button
                  key={value}
                  type="button"
                  title={title}
                  role="radio"
                  aria-checked={effectiveOutput === value}
                  className={effectiveOutput === value ? "active" : ""}
                  onClick={() => setOutput(value)}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          {effectiveOutput === "pdf" ? (
            <p className={styles.hint}>Use Make searchable above to keep the PDF and add a text layer.</p>
          ) : (
            <div className="toolbar">
              {standalone && (
                <label className="spec">
                  Language
                  <select value={ownLang} onChange={(event) => setOwnLang(event.target.value)}>
                    {(languages?.length ? languages : ["eng"]).map((code) => (
                      <option key={code} value={code}>
                        {code}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {(standalone || usingOwn) && (
                <label className="spec">
                  Pages
                  <input value={ownPages} placeholder="all" onChange={(event) => setOwnPages(event.target.value)} />
                </label>
              )}
              <label className="spec">
                Pictures
                <select value={images} onChange={(event) => setImages(event.target.value as Images)}>
                  {IMAGE_OPTIONS.map(({ value, label, title }) => (
                    <option key={value} value={value} title={title}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
              <label className="spec" title="Start each source page on a new page (Word) or mark it with a line">
                <input type="checkbox" checked={pageBreaks} onChange={(event) => setPageBreaks(event.target.checked)} />
                Page breaks
              </label>
              <span className="summary">{busy ? `Working… ${elapsed}s` : ""}</span>
              <button className="primary" disabled={busy} onClick={convert}>
                {busy ? "Reading text…" : "Convert"}
              </button>
            </div>
          )}
        </>
      )}

      {status && (
        <p className={`status ${status.kind}`} role={status.kind === "error" ? "alert" : "status"}>
          {status.text}
        </p>
      )}

      {result && (
        <div className={styles.result}>
          <div className={styles.resultHead}>
            <strong>Recognised text</strong>
            <span className={styles.actions}>
              {result.preview && (
                <>
                  <CopyButton text={() => allText(result.preview!, false)} label="Copy all text" />
                  <CopyButton text={() => allText(result.preview!, true)} label="Copy as Markdown" />
                </>
              )}
              <button type="button" className={styles.download} onClick={save}>
                Download {extension}
              </button>
            </span>
          </div>
          {result.preview ? (
            <div className={styles.pages}>
              {result.preview.pages.map((page) => (
                <section key={page.page} className={styles.page} aria-label={`Page ${page.page}`}>
                  <div className={styles.pageHead}>
                    <span>
                      Page {page.page}
                      <span className={styles.muted}>
                        {" · "}
                        {page.ocr
                          ? `read by OCR${page.confidence !== null ? `, ${Math.round(page.confidence)}% confidence` : ""}`
                          : "text from the PDF"}
                      </span>
                    </span>
                    <CopyButton text={() => pageText(page, false)} label="Copy page" variant="small" ariaLabel={`Copy page ${page.page}`} />
                  </div>
                  {page.blocks.length ? (
                    page.blocks.map((block, index) => <BlockView key={index} block={block} />)
                  ) : (
                    <p className={styles.muted}>No text was found on this page.</p>
                  )}
                </section>
              ))}
            </div>
          ) : (
            <p className={styles.muted}>No preview is available for this file.</p>
          )}
        </div>
      )}
    </div>
  );
}
