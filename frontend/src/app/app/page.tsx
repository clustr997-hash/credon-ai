import type { Metadata } from "next";
import { Workspace } from "@/components/chat/workspace";

export const metadata: Metadata = {
  title: "Workspace",
  // The workspace is the signed-in app, not a public page: robots.txt
  // already disallows /app; noindex here is the belt-and-braces copy.
  robots: { index: false, follow: false },
};

export default function AppPage() {
  return <Workspace />;
}
