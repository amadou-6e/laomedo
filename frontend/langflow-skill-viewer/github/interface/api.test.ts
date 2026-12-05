import { nodeConnectionCapabilities, privateNodeRequest } from "./api";

const selection = {
  connection_id: "selected-account", repository_url: "https://github.com/owner/private",
  kind: "pr" as const, labels: [], state: "all" as const, number: 7,
};
const originalFetch = global.fetch;
afterEach(() => { global.fetch = originalFetch; });

test("node capability uses only explicit deployment booleans", async () => {
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ enabled: true, host_connections: { issue: true, pr: false } }) });
  expect(await nodeConnectionCapabilities("issue")).toEqual({ enabled: true, host: true });
  expect(await nodeConnectionCapabilities("pr")).toEqual({ enabled: true, host: false });
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ enabled: "true", host_connections: { issue: "https://operator.invalid" } }) });
  expect(await nodeConnectionCapabilities("issue")).toEqual({ enabled: false, host: false });
});

test("selected private reads carry browser admission and the exact resource selection", async () => {
  const request = jest.fn()
    .mockResolvedValueOnce({ ok: true, json: async () => ({ ready: true, csrf_token: "test-csrf" }) })
    .mockResolvedValueOnce({ ok: true, json: async () => ({ pr: { number: 7 } }) });
  global.fetch = request;
  const controller = new AbortController();
  expect(await privateNodeRequest("inspect", selection, controller.signal)).toEqual({ pr: { number: 7 } });
  const [url, options] = request.mock.calls[1];
  expect(url).toBe("/api/v1/laomedo/private-github-nodes/inspect");
  expect(JSON.parse(options.body)).toEqual(selection);
  expect(options.credentials).toBe("same-origin");
  expect(options.headers["X-Laomedo-CSRF"]).toBe("test-csrf");
  expect(options.signal).toBe(controller.signal);
});

test("failed browser admission never attempts a private read", async () => {
  const request = jest.fn().mockResolvedValue({ ok: false, json: async () => ({ ready: true, csrf_token: "ignored" }) });
  global.fetch = request;
  await expect(privateNodeRequest("inspect", selection)).rejects.toThrow("Account session unavailable");
  expect(request).toHaveBeenCalledTimes(1);
});

test("provider failure text is not exposed as a browser error", async () => {
  global.fetch = jest.fn()
    .mockResolvedValueOnce({ ok: true, json: async () => ({ ready: true, csrf_token: "test-csrf" }) })
    .mockResolvedValueOnce({ ok: false, json: async () => ({ code: "untrusted-provider-detail", message: "private-secret" }) });
  await expect(privateNodeRequest("inspect", selection)).rejects.toThrow("Account or repository access unavailable");
});

test("malformed read responses do not expose parser details", async () => {
  global.fetch = jest.fn()
    .mockResolvedValueOnce({ ok: true, json: async () => ({ ready: true, csrf_token: "test-csrf" }) })
    .mockResolvedValueOnce({ ok: true, json: async () => { throw new SyntaxError("private-response-detail"); } });
  await expect(privateNodeRequest("inspect", selection)).rejects.toThrow("GitHub response unavailable");
});
