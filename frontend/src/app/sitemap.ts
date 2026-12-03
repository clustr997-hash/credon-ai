import type { MetadataRoute } from "next";

export const dynamic = "force-static";

/* Only real, public, indexable routes. Deliberately excluded:
 * - /app, /login, /register — the signed-in app and auth pages; robots.txt
 *   disallows them, so they must not appear here either (the old sitemap
 *   listed /login and /register while robots disallowed them).
 * - /pcl-live — a thin live observability dashboard whose content loads
 *   client-side; not a search landing page.
 * lastModified is a fixed date, bumped when a page's content actually
 * changes — the old `new Date()` changed on every build, which tells
 * crawlers every page changed when nothing did. */
const LAST_MODIFIED = new Date("2026-12-03");

const ROUTES: {
  route: string;
  changeFrequency: MetadataRoute.Sitemap[number]["changeFrequency"];
  priority: number;
}[] = [
  { route: "", changeFrequency: "weekly", priority: 1 },
  { route: "/about", changeFrequency: "monthly", priority: 0.8 },
  { route: "/help", changeFrequency: "monthly", priority: 0.8 },
  { route: "/changelog", changeFrequency: "weekly", priority: 0.6 },
  { route: "/status", changeFrequency: "daily", priority: 0.5 },
  { route: "/privacy", changeFrequency: "monthly", priority: 0.4 },
  { route: "/terms", changeFrequency: "monthly", priority: 0.4 },
];

export default function sitemap(): MetadataRoute.Sitemap {
  const base = process.env.NEXT_PUBLIC_SITE_URL || "https://credonai.web.app";
  return ROUTES.map(({ route, changeFrequency, priority }) => ({
    url: `${base}${route}`,
    lastModified: LAST_MODIFIED,
    changeFrequency,
    priority,
  }));
}
