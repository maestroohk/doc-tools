/**
 * Every tool in the suite. To add one: add an entry here and its component in components/ToolView.tsx.
 * The home page, sidebar, search and /tools/<slug> pages are all built from this list.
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
  /** Badge on the card and sidebar. */
  status?: "new" | "beta";
  /** Programs that must be installed separately, shown on the card. */
  requires?: string[];
};

export const CATEGORIES: Category[] = [
  { id: "organize", label: "Organize pages" },
  { id: "scans", label: "Scans & OCR" },
  { id: "convert", label: "Convert" },
  { id: "security", label: "Security" },
];

export const TOOLS: Tool[] = [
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
];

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
