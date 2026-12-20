import type { Metadata } from "next";
import { Inter } from "next/font/google";
import "./globals.css";
import AppShell from "../components/AppShell";

const inter = Inter({
  subsets: ["latin"],
  weight: ["400", "500", "600", "700"],
  variable: "--font-inter",
  display: "swap",
});

export const metadata: Metadata = {
  title: {
    default: "Agentic ERP",
    template: "%s · Agentic ERP",
  },
  description: "Financial, operations, and AI-assisted ERP workspace with human-in-the-loop approvals.",
  openGraph: {
    title: "Agentic ERP",
    description: "Financial, operations, and AI-assisted ERP workspace with human-in-the-loop approvals.",
    type: "website",
  },
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" className={inter.variable}>
      <body>
        <AppShell>{children}</AppShell>
      </body>
    </html>
  );
}
