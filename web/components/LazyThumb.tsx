"use client";

import { useEffect, useRef } from "react";

/** A page thumbnail that asks for its image only once it is near the visible area. */
export default function LazyThumb({ src, onVisible }: { src?: string; onVisible: () => void }) {
  const ref = useRef<HTMLSpanElement>(null);
  const visible = useRef(onVisible);
  visible.current = onVisible;

  useEffect(() => {
    if (src || !ref.current) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) visible.current();
      },
      { rootMargin: "600px 0px" },
    );
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, [src]);

  return src ? <img src={src} alt="" draggable={false} /> : <span ref={ref} className="placeholder" />;
}
