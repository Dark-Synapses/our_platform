import { afterEach, describe, expect, it, vi } from "vitest";
import { KarenBusyError, sendKarenLiveMessage } from "./karenLiveApi";

afterEach(() => { vi.unstubAllGlobals(); });

describe("Karen live API", () => {
  it.each([429, 503])("handles HTTP %i cooldown", async status => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, {
      status, headers: { "Retry-After": "2.5" },
    })));
    await expect(sendKarenLiveMessage("hello")).rejects.toMatchObject({ retryAfter: 3 });
  });
  it("caps excessive cooldown", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, {
      status: 503, headers: { "Retry-After": "999999" },
    })));
    await expect(sendKarenLiveMessage("hello")).rejects.toMatchObject({ retryAfter: 86400 });
  });
  it.each([null, "invalid", "0"])("rejects invalid cooldown %s", async raw => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, {
      status: 503, headers: raw === null ? {} : { "Retry-After": raw },
    })));
    const error = await sendKarenLiveMessage("hello").catch(e => e);
    expect(error).toBeInstanceOf(Error);
    expect(error).not.toBeInstanceOf(KarenBusyError);
  });
  it("sends same-origin request and validates answer", async () => {
    const data = { answer: "Hello", suggested_action: null };
    const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify(data)));
    vi.stubGlobal("fetch", fetcher);
    await expect(sendKarenLiveMessage("hello")).resolves.toEqual(data);
    expect(fetcher).toHaveBeenCalledWith("/api/v1/karen/chat", expect.objectContaining({
      method: "POST", credentials: "same-origin", cache: "no-store", body: JSON.stringify({ message: "hello" }),
    }));
  });
  it("rejects invalid response", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(JSON.stringify({ answer: "", suggested_action: null }))));
    await expect(sendKarenLiveMessage("hello")).rejects.toThrow("Invalid assistant response");
  });
  it("propagates network failure", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
    await expect(sendKarenLiveMessage("hello")).rejects.toThrow("offline");
  });
});
