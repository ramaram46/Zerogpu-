import type { Metadata, Viewport } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import "./globals.css";

const inter = Inter({
  subsets: ["latin"],
  variable: "--font-sans",
  display: "swap",
});

const jetbrainsMono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-mono",
  display: "swap",
});

export const metadata: Metadata = {
  title: "ZeroGPU — 100% Pure-CPU AI Compression & OpenAI-Compatible API",
  description:
    "Quantize Hugging Face LLMs to IQ2_XS, IQ3_XXS, IQ1_S, and Q4_K_M on pure CPU (0% GPU/CUDA) with distributed RPC CPU swarm support and a drop-in OpenAI /v1/chat/completions API.",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: "#FFFFFF",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" className={`${inter.variable} ${jetbrainsMono.variable}`}>
      <body className="min-h-[100dvh] bg-[#FFFFFF] text-[#09090B] font-sans antialiased overflow-x-hidden">
        {children}
      </body>
    </html>
  );
}
