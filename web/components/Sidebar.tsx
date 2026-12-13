"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { grouped, searchTools } from "@/lib/tools";

/** Searchable, grouped list of every tool. Press "/" anywhere to search. */
export default function Sidebar() {
  const pathname = usePathname();
  const router = useRouter();
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const searchRef = useRef<HTMLInputElement>(null);
  const results = searchTools(query);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const typing = event.target instanceof HTMLInputElement || event.target instanceof HTMLTextAreaElement;
      if (event.key === "/" && !typing) {
        event.preventDefault();
        setOpen(true);
        searchRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => setOpen(false), [pathname]);

  return (
    <aside className={`sidebar${open ? " open" : ""}`}>
      <div className="sidebar-head">
        <Link href="/" className="brand">
          doctools
        </Link>
        <button className="menu-toggle" aria-label="Show tools" aria-expanded={open} onClick={() => setOpen(!open)}>
          ☰
        </button>
      </div>
      <div className="sidebar-body">
        <input
          ref={searchRef}
          className="search"
          type="search"
          placeholder="Search tools  /"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && results[0]) {
              router.push(`/tools/${results[0].slug}`);
              setQuery("");
            }
            if (event.key === "Escape") setQuery("");
          }}
        />
        <nav aria-label="Tools">
          {grouped(results).map(({ category, tools }) => (
            <div key={category.id} className="nav-group">
              <h2>{category.label}</h2>
              <ul>
                {tools.map((tool) => {
                  const href = `/tools/${tool.slug}`;
                  return (
                    <li key={tool.slug}>
                      <Link href={href} className={pathname === href ? "active" : ""} aria-current={pathname === href ? "page" : undefined}>
                        <span className="icon" aria-hidden>
                          {tool.icon}
                        </span>
                        {tool.name}
                      </Link>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
          {!results.length && <p className="empty">No tool matches “{query}”.</p>}
        </nav>
      </div>
    </aside>
  );
}
