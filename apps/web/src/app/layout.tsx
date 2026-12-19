import type { Metadata } from "next";
import { Inter } from "next/font/google";

import { ThemeSync } from "@/components/theme/theme";
import { Toaster } from "@/components/ui/sonner";
import { THEME_SCRIPT } from "@/lib/theme";
import { cn } from "@/lib/utils";

import "./globals.css";

// Downloaded at build time and served from this website: browsers never contact Google.
// Inter is the only typeface (DESIGN.md); "ss01" and "cv11" are switched on in globals.css.
const inter = Inter({ subsets: ["latin"], display: "swap", variable: "--font-sans" });

export const metadata: Metadata = {
  title: "Interviewer",
  description: "AI voice interviews for hiring teams",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    // Dark by default (decisions.md D31). The <head> script removes `dark` before the first
    // paint when light was chosen, so <html> may differ from this markup: hence
    // suppressHydrationWarning, which covers this element's attributes only.
    <html lang="en" className={cn("dark h-full antialiased", "font-sans", inter.variable)} suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body className="flex min-h-full flex-col">
        <ThemeSync />
        {children}
        <Toaster position="top-right" />
      </body>
    </html>
  );
}
