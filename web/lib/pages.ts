export function toSpec(pages: Iterable<number>): string {
  const sorted = [...new Set(pages)].sort((a, b) => a - b);
  const parts: string[] = [];
  for (let i = 0; i < sorted.length; i++) {
    const start = sorted[i];
    while (sorted[i + 1] === sorted[i] + 1) i++;
    parts.push(start === sorted[i] ? `${start}` : `${start}-${sorted[i]}`);
  }
  return parts.join(",");
}

export function fromSpec(spec: string, total: number): Set<number> {
  const pages = new Set<number>();
  for (const part of spec.replace(/\s/g, "").split(",")) {
    const match = /^(\d*)(-?)(\d*)$/.exec(part);
    if (!part || !match) continue;
    const [, a, dash, b] = match;
    const start = a ? Number(a) : 1;
    const end = dash ? (b ? Number(b) : total) : start;
    for (let n = Math.max(1, start); n <= Math.min(total, end); n++) pages.add(n);
  }
  return pages;
}
