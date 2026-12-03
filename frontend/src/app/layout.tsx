import type { Metadata, Viewport } from "next";
import { Inter, Instrument_Serif, JetBrains_Mono } from "next/font/google";
import "katex/dist/katex.min.css";
import "./globals.css";
import { AppVersionCheck } from "@/components/app-version-check";

const inter = Inter({
  subsets: ["latin"],
  variable: "--font-inter",
  display: "swap",
});

const instrumentSerif = Instrument_Serif({
  subsets: ["latin"],
  weight: "400",
  style: ["normal", "italic"],
  variable: "--font-display",
  display: "swap",
});

const jetbrainsMono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-jetbrains",
  display: "swap",
});

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: "#0b0b0d",
};

export const metadata: Metadata = {
  metadataBase: new URL("https://credonai.web.app"),
  title: {
    default: "Credon AI — Think deeper. Build faster.",
    template: "%s · Credon AI",
  },
  description:
    "Credon is an AI workspace that researches the web, reads your documents, writes and runs code, and reasons through hard problems — built for students, researchers and builders.",
  alternates: {
    canonical: "/",
  },
  robots: {
    index: true,
    follow: true,
  },
  manifest: "/manifest.webmanifest",
  icons: {
    icon: "/credon-logo.svg",
    shortcut: "/credon-logo.svg",
    // SVG best-effort: iOS ignores SVG touch icons, so iPhones fall back
    // to a screenshot; a PNG can be uploaded via the GitHub web UI later.
    // Android uses the manifest's SVG icon (see credon-avatar-icon.svg).
    apple: "/credon-avatar-icon.svg",
  },
  openGraph: {
    title: "Credon AI — Think deeper. Build faster.",
    description:
      "One question in. Finished work out. Credon researches the live web, reads your documents, and does the job — with sources you can check.",
    url: "https://credonai.web.app",
    siteName: "Credon AI",
    locale: "en_US",
    type: "website",
    images: [
      {
        url: "/og-image.png",
        width: 1200,
        height: 630,
        alt: "Credon AI — One question in. Finished work out. Research · Reason · Build.",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: "Credon AI — Think deeper. Build faster.",
    description:
      "One question in. Finished work out. Credon researches the live web, reads your documents, and does the job — with sources you can check.",
    images: ["/og-image.png"],
  },
};

/* Structured data — only claims that are true and already stated on the
 * site itself. No ratings, user counts, awards, or reviews: none exist. */
const JSON_LD = {
  "@context": "https://schema.org",
  "@graph": [
    {
      "@type": "Organization",
      name: "Credon AI",
      url: "https://credonai.web.app",
      description:
        "Credon is an AI workspace that researches the live web, reads documents, writes and runs code, and reasons through hard problems — built for students, researchers and builders.",
      founder: { "@type": "Person", name: "Swapnil" },
    },
    {
      "@type": "WebSite",
      name: "Credon AI",
      url: "https://credonai.web.app",
      description:
        "Credon is an AI workspace that researches the live web, reads documents, writes and runs code, and reasons through hard problems.",
      inLanguage: "en",
    },
    {
      "@type": "SoftwareApplication",
      name: "Credon AI",
      url: "https://credonai.web.app",
      applicationCategory: "UtilitiesApplication",
      operatingSystem: "Web browser",
      offers: { "@type": "Offer", price: "0", priceCurrency: "USD" },
      description:
        "Free AI workspace: research with live sources, exam prep, document reading, agent jobs, and an Answer Refinery that blends the best of several AI answers.",
    },
  ],
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html
      lang="en"
      className={`${inter.variable} ${instrumentSerif.variable} ${jetbrainsMono.variable}`}
      data-theme="dark"
      suppressHydrationWarning
    >
      <body className="antialiased">
        <a href="#main" className="skip-link">
          Skip to content
        </a>
        <script
          type="application/ld+json"
          dangerouslySetInnerHTML={{ __html: JSON.stringify(JSON_LD) }}
        />
        {children}
        <AppVersionCheck />
      </body>
    </html>
  );
}
