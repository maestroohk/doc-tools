"use client";

import Link from "next/link";
import { useState } from "react";
import { TOOLS, grouped, searchTools } from "@/lib/tools";

/** Home page: every tool, grouped by category, with search. */
export default function ToolGallery() {
  const [query, setQuery] = useState("");
  const results = searchTools(query);

  return (
    <>
      <input
        className="search search-large"
        type="search"
        aria-label="Search tools"
        placeholder={`Search ${TOOLS.length} tools`}
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        autoFocus
      />
      <div className="catalog">
        {grouped(results).map(({ category, tools }) => (
          <section key={category.id}>
            <h2>{category.label}</h2>
            <ul className="tool-list">
              {tools.map((tool) => (
                <li key={tool.slug}>
                  <Link href={`/tools/${tool.slug}`}>
                    <span className="tool-name">
                      {tool.name}
                      {tool.status && <span className="flag">{tool.status === "new" ? "New" : "Beta"}</span>}
                    </span>
                    <span className="tool-summary">
                      {tool.summary}
                      {tool.requires && <em> Needs {tool.requires.join(", ")}.</em>}
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
      {!results.length && <p className="empty">No tool matches “{query}”.</p>}
    </>
  );
}
