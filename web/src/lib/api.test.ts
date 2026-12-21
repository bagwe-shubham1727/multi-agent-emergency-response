import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, backendName, listRuns } from "./api";

afterEach(() => vi.unstubAllGlobals());

const stubFetch = (res: Response) => {
  const fetch = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>(async () => res);
  vi.stubGlobal("fetch", fetch);
  return fetch;
};

describe("listRuns", () => {
  it("asks for recorded runs only, with the filters that are set", async () => {
    const fetch = stubFetch(new Response("[]", { status: 200 }));
    await listRuns({ scenario: "surge", condition: undefined, backend: "offline" });
    const qs = new URLSearchParams(fetch.mock.calls[0][0].split("?")[1]);
    expect(Object.fromEntries(qs)).toEqual({ limit: "500", source: "recorded", scenario: "surge", backend: "offline" });
  });

  it("turns an error reply into an ApiError carrying the API's detail", async () => {
    stubFetch(new Response(JSON.stringify({ detail: "rate limit: 120 reads per minute" }), { status: 429 }));
    const error = await listRuns({}).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 429, message: "rate limit: 120 reads per minute" });
  });

  it("falls back to the status text when the error body is not JSON", async () => {
    stubFetch(new Response("<html>", { status: 502, statusText: "Bad Gateway" }));
    await expect(listRuns({})).rejects.toMatchObject({ status: 502, message: "Bad Gateway" });
  });
});

describe("backendName", () => {
  it.each([
    ["offline", "Rule policy"],
    ["llm-assist-gpt-4.1-mini", "gpt-4.1-mini, assisted"],
    ["llm-gpt-4.1-mini", "gpt-4.1-mini"],
    ["something-else", "something-else"],
  ])("%s -> %s", (label, name) => expect(backendName(label)).toBe(name));
});
