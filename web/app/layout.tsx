import type { Metadata, Viewport } from "next";
import { Inter, Space_Grotesk } from "next/font/google";
import type { ReactNode } from "react";
import Sidebar from "@/components/Sidebar";
import "./globals.css";

// Fonts are downloaded at build time and served from this app, so it still works offline.
const heading = Space_Grotesk({ subsets: ["latin"], weight: ["500", "600"], variable: "--font-head" });
const body = Inter({ subsets: ["latin"], variable: "--font-body" });

export const metadata: Metadata = {
  title: "doctools",
  description: "Offline document tools",
};

export const viewport: Viewport = { width: "device-width", initialScale: 1 };

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" className={`${heading.variable} ${body.variable}`}>
      <body>
        <div className="app">
          <Sidebar />
          <main className="content">{children}</main>
        </div>
      </body>
    </html>
  );
}
