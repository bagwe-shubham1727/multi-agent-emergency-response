import type { NextConfig } from "next";

const dev = process.env.NODE_ENV === "development";

// The playground takes an OpenAI key, so the page must not be framable or load scripts from elsewhere.
// 'unsafe-inline' scripts: statically rendered pages carry Next's inline bootstrap and cannot use a per-request nonce.
// connect-src: the API is same origin (/api/*); replays fetch event logs straight from public Vercel Blob.
const CSP = [
  "default-src 'self'",
  `script-src 'self' 'unsafe-inline'${dev ? " 'unsafe-eval'" : ""}`,
  "style-src 'self' 'unsafe-inline'",
  "font-src 'self'",
  "img-src 'self' data: blob:",
  "connect-src 'self' https://*.public.blob.vercel-storage.com",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
  "frame-ancestors 'none'",
].join("; ");

const nextConfig: NextConfig = {
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "Content-Security-Policy", value: CSP },
          { key: "Referrer-Policy", value: "no-referrer" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
        ],
      },
    ];
  },
  // Dev only: on Vercel, vercel.json routes /api/* to the FastAPI service before Next sees it.
  async rewrites() {
    if (process.env.NODE_ENV !== "development") return [];
    const api = process.env.API_DEV_URL ?? "http://127.0.0.1:8000";
    return [{ source: "/api/:path+", destination: `${api}/api/:path+` }];
  },
  cacheComponents: true,
  partialPrefetching: true,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
