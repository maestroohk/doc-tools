import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import ToolView from "@/components/ToolView";
import { CATEGORIES, TOOLS, findTool } from "@/lib/tools";

type Props = { params: Promise<{ slug: string }> };

export function generateStaticParams() {
  return TOOLS.map((tool) => ({ slug: tool.slug }));
}

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const tool = findTool((await params).slug);
  return { title: tool ? `${tool.name} · doctools` : "doctools" };
}

export default async function ToolPage({ params }: Props) {
  const tool = findTool((await params).slug);
  if (!tool) notFound();
  const category = CATEGORIES.find((c) => c.id === tool.category);

  return (
    <>
      <header className="page-head">
        <p className="crumbs">
          <Link href="/">All tools</Link> / {category?.label}
        </p>
        <h1>{tool.name}</h1>
        <p>{tool.summary} Files are processed on this computer and never uploaded anywhere.</p>
      </header>
      <ToolView slug={tool.slug} />
    </>
  );
}
