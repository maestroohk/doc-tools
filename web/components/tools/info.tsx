"use client";

import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { usePdfPreview } from "@/lib/usePdfPreview";
import { PdfDropzone, StatusLine } from "@/components/PdfDropzone";

type Page = {
  number: number;
  width_mm: number;
  height_mm: number;
  width_in: number;
  height_in: number;
  size: string;
  rotation: number;
  has_text: boolean;
  images: number;
  scan: boolean;
};

type Info = {
  file: { name: string; size: number };
  version: string;
  page_count: number;
  encrypted: boolean;
  encryption: { method: string; allowed: string[]; denied: string[] } | null;
  metadata: Record<string, string>;
  xmp: boolean;
  page_sizes: { first: number; last: number; size: string }[];
  pages: Page[];
  scanned_pages: number[];
  pages_without_text: number[];
  fonts: { name: string; type: string; embedded: boolean; subset: boolean; pages: number[] }[];
  images: { count: number; unique: number; largest: { width: number; height: number; page: number } | null; filters: Record<string, number> };
  attachments: { name: string; size: number }[];
  bookmarks: number;
  form_fields: number;
  links: number;
  javascript: boolean;
  layers: string[];
  tagged: boolean;
};

const table: CSSProperties = { width: "100%", borderCollapse: "collapse", margin: "8px 0 0", fontSize: 14 };
const cell: CSSProperties = { padding: "6px 10px 6px 0", borderBottom: "1px solid var(--line)", textAlign: "left", verticalAlign: "top" };
const head: CSSProperties = { ...cell, color: "var(--muted)", fontWeight: 400 };
const label: CSSProperties = { ...cell, width: 180, color: "var(--muted)" };

/** "1–3, 5" from page numbers. */
function ranges(numbers: number[]): string {
  const parts: string[] = [];
  const sorted = [...new Set(numbers)].sort((a, b) => a - b);
  for (let i = 0; i < sorted.length; i++) {
    const start = sorted[i];
    while (sorted[i + 1] === sorted[i] + 1) i++;
    parts.push(start === sorted[i] ? `${start}` : `${start}–${sorted[i]}`);
  }
  return parts.join(", ");
}

function bytes(size: number): string {
  if (size < 1024) return `${size} bytes`;
  if (size < 1024 ** 2) return `${(size / 1024).toFixed(1)} KB`;
  if (size < 1024 ** 3) return `${(size / 1024 ** 2).toFixed(1)} MB`;
  return `${(size / 1024 ** 3).toFixed(1)} GB`;
}

/** Consecutive pages that look the same, as one row. */
function pageRuns(pages: Page[]) {
  const key = (p: Page) => [p.size, p.width_mm, p.height_mm, p.rotation, p.has_text, p.images, p.scan].join("|");
  const runs: { first: Page; last: number }[] = [];
  for (const page of pages) {
    const run = runs.at(-1);
    if (run && key(run.first) === key(page) && run.last === page.number - 1) run.last = page.number;
    else runs.push({ first: page, last: page.number });
  }
  return runs;
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="notice">
      <h2 style={{ margin: 0, fontSize: 17 }}>{title}</h2>
      {children}
    </section>
  );
}

function Rows({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <table style={table}>
      <tbody>
        {rows.map(([name, value]) => (
          <tr key={name}>
            <th scope="row" style={label}>
              {name}
            </th>
            <td style={cell}>{value}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Shows everything worth knowing about a PDF: sizes, fonts, images, scans, attachments and more. */
export default function InfoTool() {
  const [result, setResult] = useState<{ info: Info; report: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const preview = usePdfPreview(() => {
    setResult(null);
  });
  const { file, total, password, setStatus } = preview;

  const latest = useRef<File | null>(null);

  async function inspect(target: File) {
    latest.current = target;
    setBusy(true);
    setStatus({ kind: "info", text: "Reading document details…" });
    try {
      const form = new FormData();
      form.append("file", target);
      if (password) form.append("password", password);
      const response = await fetch("/api/pdf/info", { method: "POST", body: form });
      const data = await response.json();
      if (latest.current !== target) return; // another PDF was opened meanwhile
      if (!response.ok) throw new Error(data.error ?? response.statusText);
      setResult(data);
      setStatus(null);
    } catch (error) {
      setStatus({ kind: "error", text: (error as Error).message });
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    if (file && total > 0) void inspect(file);
    // Runs once per opened file (total is set when the PDF has loaded).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [file, total]);

  async function copy() {
    if (!result) return;
    await navigator.clipboard.writeText(result.report);
    setStatus({ kind: "ok", text: "Copied the report" });
  }

  function saveJson() {
    if (!result || !file) return;
    const blob = new Blob([JSON.stringify(result.info, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    Object.assign(document.createElement("a"), { href: url, download: `${file.name.replace(/\.pdf$/i, "")}-info.json` }).click();
    URL.revokeObjectURL(url);
  }

  const info = result?.info;
  const yes = (flag: boolean) => (flag ? "Yes" : "No");

  return (
    <section className="picker">
      <PdfDropzone preview={preview} />

      {info && (
        <>
          <div className="toolbar">
            <span className="summary">
              {busy && "Updating… "}
              {info.page_count} pages · {bytes(info.file.size)} · PDF {info.version}
              {info.scanned_pages.length > 0 && ` · ${info.scanned_pages.length} scanned`}
            </span>
            <button className="link-button" onClick={copy}>
              Copy as text
            </button>
            <button className="primary" onClick={saveJson}>
              Download JSON
            </button>
          </div>

          <Section title="Overview">
            <Rows
              rows={[
                ["File", `${info.file.name} (${bytes(info.file.size)})`],
                ["PDF version", info.version],
                ["Pages", info.page_count],
                ["Encrypted", info.encryption ? `Yes, ${info.encryption.method}` : "No"],
                ...(info.encryption
                  ? ([
                      ["Allowed", info.encryption.allowed.join(", ") || "Nothing"],
                      ["Not allowed", info.encryption.denied.join(", ") || "Nothing"],
                    ] as [string, ReactNode][])
                  : []),
                ["Tagged PDF", yes(info.tagged)],
                ["XMP metadata", yes(info.xmp)],
                ...Object.entries(info.metadata).map(([key, value]) => [key, value] as [string, ReactNode]),
              ]}
            />
          </Section>

          <Section title="Pages">
            <Rows
              rows={[
                ["Sizes", info.page_sizes.map((g) => `${g.first === g.last ? g.first : `${g.first}–${g.last}`}: ${g.size}`).join("; ")],
                ["Scanned pages", ranges(info.scanned_pages) || "None"],
                ["Without text", ranges(info.pages_without_text) || "None"],
              ]}
            />
            <table style={table}>
              <thead>
                <tr>
                  <th style={head}>Pages</th>
                  <th style={head}>Size</th>
                  <th style={head}>Millimetres</th>
                  <th style={head}>Inches</th>
                  <th style={head}>Rotation</th>
                  <th style={head}>Text</th>
                  <th style={head}>Images</th>
                  <th style={head}>Scan</th>
                </tr>
              </thead>
              <tbody>
                {pageRuns(info.pages).map(({ first: p, last }) => (
                  <tr key={p.number}>
                    <td style={cell}>{p.number === last ? p.number : `${p.number}–${last}`}</td>
                    <td style={cell}>{p.size}</td>
                    <td style={cell}>
                      {p.width_mm} × {p.height_mm}
                    </td>
                    <td style={cell}>
                      {p.width_in} × {p.height_in}
                    </td>
                    <td style={cell}>{p.rotation}°</td>
                    <td style={cell}>{yes(p.has_text)}</td>
                    <td style={cell}>{p.images}</td>
                    <td style={cell}>{yes(p.scan)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Section>

          <Section title="Fonts">
            {info.fonts.length ? (
              <table style={table}>
                <thead>
                  <tr>
                    <th style={head}>Name</th>
                    <th style={head}>Type</th>
                    <th style={head}>Embedded</th>
                    <th style={head}>Pages</th>
                  </tr>
                </thead>
                <tbody>
                  {info.fonts.map((font) => (
                    <tr key={`${font.name}|${font.type}|${font.embedded}`}>
                      <td style={cell}>{font.name}</td>
                      <td style={cell}>{font.type}</td>
                      <td style={cell}>{font.subset ? "Yes (subset)" : yes(font.embedded)}</td>
                      <td style={cell}>{ranges(font.pages)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p>No fonts (the pages have no real text).</p>
            )}
          </Section>

          <Section title="Images">
            <Rows
              rows={[
                ["On pages", `${info.images.count} (${info.images.unique} distinct)`],
                [
                  "Largest",
                  info.images.largest
                    ? `${info.images.largest.width} × ${info.images.largest.height} px (page ${info.images.largest.page})`
                    : "None",
                ],
                [
                  "Formats",
                  Object.entries(info.images.filters)
                    .map(([name, count]) => `${name} (${count})`)
                    .join(", ") || "None",
                ],
              ]}
            />
          </Section>

          <Section title="Extras">
            <Rows
              rows={[
                ["Bookmarks", info.bookmarks],
                ["Form fields", info.form_fields],
                ["Links", info.links],
                ["JavaScript", yes(info.javascript)],
                ["Layers", info.layers.join(", ") || "None"],
                [
                  "Attachments",
                  info.attachments.length
                    ? info.attachments.map((a) => `${a.name} (${bytes(a.size)})`).join(", ")
                    : "None",
                ],
              ]}
            />
          </Section>
        </>
      )}

      <StatusLine preview={preview} />
    </section>
  );
}
