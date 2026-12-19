import type { Metadata } from "next";
import { Inter } from "next/font/google";

import { Toaster } from "@/components/ui/sonner";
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
    // Dark only (decisions.md D29): the `dark` class also switches native controls.
    <html lang="en" className={cn("dark h-full antialiased", "font-sans", inter.variable)}>
      <body className="flex min-h-full flex-col">
        {children}
        <Toaster position="top-right" />
      </body>
    </html>
  );
}
