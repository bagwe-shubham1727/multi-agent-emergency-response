import type { Metadata } from "next";
import { Atkinson_Hyperlegible_Mono, Host_Grotesk } from "next/font/google";
import Link from "next/link";
import { REPO } from "@/lib/site";
import "./globals.css";
import { Providers } from "./providers";

const sans = Host_Grotesk({ subsets: ["latin"], weight: ["400", "500"], variable: "--font-host" });
const mono = Atkinson_Hyperlegible_Mono({ subsets: ["latin"], weight: ["400", "500"], variable: "--font-atkinson" });

export const metadata: Metadata = {
  title: { default: "Dispatch record", template: "%s · Dispatch record" },
  description:
    "Six LLM agents dispatch a simulated city's ambulances and negotiate for hospital beds. Replay the recorded runs or start one.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${sans.variable} ${mono.variable}`}>
      <body>
        <Providers>
          <header className="nav">
            <div className="container nav__bar">
              <Link href="/" className="nav__mark">
                Dispatch record
              </Link>
              <nav aria-label="Main" className="nav__links">
                <Link href="/runs">Recorded runs</Link>
                <Link href="/playground">Playground</Link>
                <a href={REPO}>Source</a>
              </nav>
            </div>
          </header>
          {children}
        </Providers>
      </body>
    </html>
  );
}
