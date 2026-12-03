import type { Metadata } from "next";

/* The status page itself is a client component (it polls the backend's
 * live health endpoints), so its metadata lives here in the route layout. */
export const metadata: Metadata = {
  title: "System status",
  description:
    "Live status of Credon: whether the engine is up, which model providers (DeepSeek, Groq, Gemini and others) are responding, whether web search works, and whether storage is connected — read straight from the backend's own health endpoints.",
  alternates: { canonical: "/status" },
};

export default function StatusLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return children;
}
