"use client";

import { useEffect, useRef, useState } from "react";
import { API_URL } from "@/lib/constants";

/** The server's notice (e.g. that a public demo sends audio to an external provider), on every page. */
export function DemoBanner() {
  const [notice, setNotice] = useState("");
  const banner = useRef<HTMLDivElement>(null);

  useEffect(() => {
    fetch(`${API_URL}/health/notice`)
      .then((response) => (response.ok ? response.json() : { notice: "" }))
      .then((body: { notice: string }) => setNotice(body.notice))
      .catch(() => setNotice(""));
  }, []);

  // Full-height layouts subtract this, so the banner does not push their bottom off screen.
  useEffect(() => {
    const element = banner.current;
    if (!element) return;
    const root = document.documentElement.style;
    const observer = new ResizeObserver(() => root.setProperty("--notice-height", `${element.offsetHeight}px`));
    observer.observe(element);
    return () => {
      observer.disconnect();
      root.removeProperty("--notice-height");
    };
  }, [notice]);

  if (!notice) return null;

  return (
    <div ref={banner} role="status" className="sticky top-0 z-40 border-b border-border bg-muted px-4 py-2 text-center text-sm font-medium text-foreground">
      {notice}
    </div>
  );
}
