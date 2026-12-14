/**
 * Every tool in the suite. The home page, sidebar, search and /tools/<slug> pages are built from this list.
 *
 * To add a tool: add an entry here, put its screen in components/tools/<slug>.tsx and map it in
 * components/ToolView.tsx. Tools with `status: "soon"` are planned: they are hidden everywhere until
 * that line is removed (or changed to "new").
 */

export type Category = { id: string; label: string };

export type Tool = {
  slug: string;
  name: string;
  category: Category["id"];
  /** One line on the card and under the page title. */
  summary: string;
  /** Extra words people might search for. */
  keywords: string[];
  /** "new"/"beta" show a flag; "soon" hides the tool until it is built. */
  status?: "new" | "beta" | "soon";
  /** Programs that must be installed separately, shown on the card. */
  requires?: string[];
};

export const CATEGORIES: Category[] = [
  { id: "organize", label: "Organize pages" },
  { id: "scans", label: "Scans & OCR" },
  { id: "edit", label: "Edit & annotate" },
  { id: "convert", label: "Convert" },
  { id: "security", label: "Security & privacy" },
  { id: "inspect", label: "Inspect" },
];

const ALL_TOOLS: Tool[] = [
  // ---- Organize pages ----
  {
    slug: "merge",
    name: "Merge PDFs",
    category: "organize",
    summary: "Combine several PDFs into one, choosing and ordering the pages.",
    keywords: ["combine", "join", "append", "concatenate", "add", "together"],
    status: "new",
  },
  {
    slug: "remove-pages",
    name: "Remove or keep pages",
    category: "organize",
    summary: "Delete pages from a PDF, or keep only the ones you pick.",
    keywords: ["delete", "trim", "extract", "select"],
  },
  {
    slug: "reorder",
    name: "Reorder pages",
    category: "organize",
    summary: "Drag pages into a new order, or move a selection to any position.",
    keywords: ["sort", "arrange", "order", "move", "rearrange"],
  },
  {
    slug: "rotate",
    name: "Rotate pages",
    category: "organize",
    summary: "Turn one, some or all pages by 90, 180 or 270 degrees.",
    keywords: ["turn", "landscape", "portrait", "orientation", "upside down", "sideways"],
  },
  {
    slug: "split",
    name: "Split PDF",
    category: "organize",
    summary: "Cut a PDF into several files by page ranges, every N pages, or at bookmarks.",
    keywords: ["divide", "separate", "cut", "ranges", "chapters", "bookmarks"],
  },
  {
    slug: "insert",
    name: "Insert or duplicate pages",
    category: "organize",
    summary: "Add blank pages or pages from another PDF at any position, or duplicate pages.",
    keywords: ["add", "blank", "copy", "duplicate", "insert", "page"],
  },

  // ---- Scans & OCR ----
  {
    slug: "split-scans",
    name: "Split into scans",
    category: "scans",
    summary: "Turn a scanned PDF into one image (or PDF) per page, in a .zip.",
    keywords: ["images", "jpg", "png", "export", "pages", "split", "zip"],
  },
  {
    slug: "ocr",
    name: "Make searchable (OCR)",
    category: "scans",
    summary: "Read the text in a scanned PDF so you can search, select and copy it.",
    keywords: ["ocr", "text", "recognize", "searchable", "tesseract", "copy"],
    requires: ["Tesseract"],
  },
  { slug: "scan-to-word", name: "Scans to Word or Markdown", category: "scans", summary: "Turn scanned pages or photos into an editable Word, Markdown or text file.", keywords: ["ocr", "word", "docx", "markdown", "text", "photo", "image", "editable", "copy"], requires: ["Tesseract"], status: "new" },
  {
    slug: "images-to-pdf",
    name: "Images to PDF",
    category: "scans",
    summary: "Turn photos and scanned images into one PDF, in the order you choose.",
    keywords: ["jpg", "jpeg", "png", "photos", "pictures", "convert", "combine"],
  },
  {
    slug: "remove-blank",
    name: "Remove blank pages",
    category: "scans",
    summary: "Find empty pages (like the backs of single-sided scans) and drop them.",
    keywords: ["blank", "empty", "white", "backs", "delete"],
  },
  {
    slug: "compress",
    name: "Shrink PDF",
    category: "scans",
    summary: "Make a big scanned PDF small enough to email, with size presets.",
    keywords: ["compress", "reduce", "size", "smaller", "email", "optimize", "mb"],
  },
  {
    slug: "clean-scan",
    name: "Clean up scans",
    category: "scans",
    summary: "Straighten tilted pages, crop dark scanner edges and remove specks.",
    keywords: ["deskew", "straighten", "crop", "borders", "despeckle", "tilt", "black and white"],
  },
  {
    slug: "phone-scans",
    name: "Fix phone scans",
    category: "scans",
    summary: "Flatten photos of pages taken with a phone: cut away the background, fix the angle, even out shadows and page sizes.",
    keywords: ["phone", "camera", "photo", "perspective", "crop", "background", "shadow", "uneven", "blurry", "shaky", "camscanner"],
    status: "new",
  },
  {
    slug: "split-spreads",
    name: "Split book spreads",
    category: "scans",
    summary: "Cut two-page scans of open books into single pages.",
    keywords: ["book", "spread", "two pages", "gutter", "halve", "double"],
  },
  {
    slug: "barcodes",
    name: "Read barcodes & QR codes",
    category: "scans",
    summary: "List every barcode and QR code in a PDF, page by page.",
    keywords: ["qr", "barcode", "scan", "code", "read", "csv"],
  },
  {
    slug: "split-stack",
    name: "Split a scanned stack",
    category: "scans",
    summary: "Separate one long scan of many documents at blank pages or QR cover sheets.",
    keywords: ["separate", "stack", "batch", "blank", "separator", "qr", "cover sheet", "documents"],
  },

  // ---- Edit & annotate ----
  {
    slug: "watermark",
    name: "Watermark or stamp",
    category: "edit",
    summary: "Add text or an image across pages, like CONFIDENTIAL, COPY or PAID.",
    keywords: ["stamp", "confidential", "draft", "copy", "paid", "logo", "overlay"],
  },
  {
    slug: "remove-watermark",
    name: "Remove watermark",
    category: "edit",
    summary: "Take out watermarks and stamps that were added to a PDF, like DRAFT or CONFIDENTIAL.",
    keywords: ["unwatermark", "remove stamp", "delete watermark", "draft", "confidential", "clean"],
    status: "new",
  },
  {
    slug: "page-numbers",
    name: "Page numbers",
    category: "edit",
    summary: "Number pages, add headers and footers, or Bates numbers for legal files.",
    keywords: ["numbering", "header", "footer", "bates", "page x of y"],
  },
  {
    slug: "resize",
    name: "Resize pages",
    category: "edit",
    summary: "Change page size, such as Letter to A4, fitting the content.",
    keywords: ["a4", "letter", "legal", "page size", "scale", "paper"],
  },
  {
    slug: "crop",
    name: "Crop pages",
    category: "edit",
    summary: "Trim margins, automatically or with a crop box you set.",
    keywords: ["trim", "margins", "cut", "whitespace", "crop box"],
  },

  {
    slug: "fill-sign",
    name: "Fill & sign",
    category: "edit",
    summary: "Click on a page to add text, dates, ticks, images or your signature.",
    keywords: ["sign", "signature", "fill", "text", "date", "initials", "type on pdf", "add text", "image"],
    status: "new",
  },
  {
    slug: "fill-form",
    name: "Fill PDF forms",
    category: "edit",
    summary: "Fill in a PDF's form fields, or fill many copies from a spreadsheet.",
    keywords: ["form", "fields", "fill", "acroform", "csv", "mail merge", "checkbox"],
    status: "new",
  },
  {
    slug: "flatten",
    name: "Flatten",
    category: "edit",
    summary: "Bake form fields and comments into the page so they can't be changed.",
    keywords: ["flatten", "lock", "forms", "annotations", "comments", "bake", "final"],
    status: "new",
  },

  // ---- Convert ----
  { slug: "pdf-to-word", name: "PDF to Word", category: "convert", summary: "Turn a PDF into an editable Word document, keeping headings, bold, tables, links and images.", keywords: ["word", "docx", "doc", "editable", "convert", "markdown", "md", "tables", "office"], status: "new" },
  {
    slug: "to-text",
    name: "PDF to text",
    category: "convert",
    summary: "Get the text out of a PDF as plain text or Markdown.",
    keywords: ["text", "txt", "markdown", "md", "extract", "copy"],
  },
  {
    slug: "tables",
    name: "Tables to Excel",
    category: "convert",
    summary: "Find tables in a PDF and save them as an Excel workbook or CSV files.",
    keywords: ["excel", "xlsx", "csv", "spreadsheet", "table", "extract"],
  },
  {
    slug: "pdfa",
    name: "PDF to PDF/A",
    category: "convert",
    summary: "Convert to PDF/A, the long-term archive format courts and governments ask for.",
    keywords: ["archive", "pdf/a", "pdfa", "court", "filing", "long-term"],
    requires: ["Ghostscript"],
  },

  // ---- Security & privacy ----
  {
    slug: "password",
    name: "Add or remove a password",
    category: "security",
    summary: "Lock a PDF with a password, or save an unlocked copy.",
    keywords: ["password", "encrypt", "decrypt", "lock", "unlock", "protect"],
  },
  {
    slug: "permissions",
    name: "Restrict printing & copying",
    category: "security",
    summary: "Stop people printing, copying or editing a PDF.",
    keywords: ["permissions", "no print", "no copy", "restrict", "owner password"],
  },
  {
    slug: "clean-metadata",
    name: "Remove hidden data",
    category: "security",
    summary: "Strip author, software, history, attachments and scripts before sharing.",
    keywords: ["metadata", "privacy", "author", "strip", "clean", "hidden", "xmp"],
  },

  {
    slug: "redact",
    name: "Redact",
    category: "security",
    summary: "Black out text or areas and permanently delete what's underneath.",
    keywords: ["redact", "black out", "censor", "hide", "remove text", "privacy", "gdpr", "pii"],
    status: "new",
  },

  // ---- Inspect ----
  {
    slug: "info",
    name: "Document info",
    category: "inspect",
    summary: "Page sizes, fonts, images, metadata, and which pages are scans.",
    keywords: ["properties", "metadata", "fonts", "details", "inspect", "page size"],
  },
  {
    slug: "extract",
    name: "Extract images & attachments",
    category: "inspect",
    summary: "Save every embedded image, attached file and link from a PDF.",
    keywords: ["images", "attachments", "links", "embedded", "export", "pictures"],
  },
  {
    slug: "bookmarks",
    name: "Bookmarks",
    category: "inspect",
    summary: "See, edit or create a PDF's bookmarks (table of contents).",
    keywords: ["outline", "toc", "table of contents", "chapters", "navigation"],
  },
  {
    slug: "compare",
    name: "Compare PDFs",
    category: "inspect",
    summary: "See what changed between two versions of a PDF, page by page.",
    keywords: ["diff", "compare", "changes", "versions", "difference", "redline"],
    status: "new",
  },
];

/** Tools that are built (planned "soon" tools are left out everywhere). */
export const TOOLS: Tool[] = ALL_TOOLS.filter((tool) => tool.status !== "soon");

export function findTool(slug: string): Tool | undefined {
  return TOOLS.find((tool) => tool.slug === slug);
}

export function searchTools(query: string): Tool[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return TOOLS;
  return TOOLS.filter((tool) => {
    const haystack = [tool.name, tool.summary, tool.category, ...tool.keywords].join(" ").toLowerCase();
    return words.every((word) => haystack.includes(word));
  });
}

/** Categories that have at least one of the given tools, each with its tools. */
export function grouped(tools: Tool[]): { category: Category; tools: Tool[] }[] {
  return CATEGORIES.map((category) => ({ category, tools: tools.filter((t) => t.category === category.id) })).filter(
    (group) => group.tools.length,
  );
}
