"use client";

import Link from "next/link";
import { useState } from "react";
import { TOOLS, grouped, searchTools } from "@/lib/tools";

/** Home page: every tool as a card, grouped by category, with search. */
export default function ToolGallery() {
  const [query, setQuery] = useState("");
  const results = searchTools(query);

  return (
    <>
      <input
        className="search search-large"
        type="search"
        placeholder={`Search ${TOOLS.length} tools…`}
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        autoFocus
      />
      {grouped(results).map(({ category, tools }) => (
        <section key={category.id} className="gallery-group">
          <h2>{category.label}</h2>
          <div className="cards">
            {tools.map((tool) => (
              <Link key={tool.slug} href={`/tools/${tool.slug}`} className="card">
                <span className="icon" aria-hidden>
                  {tool.icon}
                </span>
                <strong>{tool.name}</strong>
                <span>{tool.summary}</span>
              </Link>
            ))}
          </div>
        </section>
      ))}
      {!results.length && <p className="empty">No tool matches “{query}”.</p>}
    </>
  );
}
