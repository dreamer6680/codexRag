import { IBM_Plex_Mono, IBM_Plex_Sans } from "next/font/google";
import { AppProviders } from "@/store/provider";
import "./globals.css";

const plexSans = IBM_Plex_Sans({
  subsets: ["latin"],
  weight: ["400", "500", "600"],
  variable: "--font-plex-sans",
});

const plexMono = IBM_Plex_Mono({
  subsets: ["latin"],
  weight: ["400", "500"],
  variable: "--font-plex-mono",
});

export const metadata = {
  title: "知见 · 私人知识库",
  description: "可追溯的私人 RAG 知识工作台",
};

export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <html
      lang="zh-CN"
      data-density="comfortable"
      suppressHydrationWarning
      className={`${plexSans.variable} ${plexMono.variable}`}
    >
      <body
        suppressHydrationWarning
        className="font-sans antialiased bg-[var(--ground)] text-[var(--text)]"
      >
        <AppProviders>{children}</AppProviders>
      </body>
    </html>
  );
}
