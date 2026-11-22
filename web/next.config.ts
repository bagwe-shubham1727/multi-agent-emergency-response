import type { NextConfig } from "next";

const nextConfig: NextConfig = {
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
