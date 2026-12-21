// Server-only reads for server components: same API, reached over Vercel's private service binding.
import { headers } from "next/headers";
import { cache } from "react";
import { ApiError, api, type StoredRun } from "./api";

// API_INTERNAL_URL is the "api" service binding in vercel.json; locally, the uvicorn dev server.
const API = process.env.API_INTERNAL_URL ?? process.env.API_DEV_URL ?? "http://127.0.0.1:8000";

/** One stored run, or null when there is none; deduplicated within a request. */
export const fetchRun = cache(async (id: string): Promise<StoredRun | null> => {
  // Pass the visitor's IP on, so the API's per-IP read limit is not one bucket shared by every visitor.
  // Vercel rewrites x-forwarded-for on the service binding, so the API trusts x-visitor-ip, but only
  // alongside the shared secret (server/api.py client_ip).
  const ip = (await headers()).get("x-forwarded-for");
  const secret = process.env.INTERNAL_API_SECRET;
  try {
    return await api<StoredRun>(new URL(`/api/runs/${encodeURIComponent(id)}`, API).toString(), {
      headers: {
        ...(ip ? { "x-forwarded-for": ip } : {}),
        ...(ip && secret ? { "x-visitor-ip": ip, "x-internal-secret": secret } : {}),
      },
      cache: "no-store",
    });
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
});
