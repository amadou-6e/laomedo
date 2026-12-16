import { githubRunHeaders, forgetGitHubRunPlan } from "./runApproval";
import { showGitHubRunApproval } from "./GitHubRunApprovalDialog";

let mockInvalidate: () => void;
jest.mock("./GitHubRunApprovalDialog", () => ({ showGitHubRunApproval: jest.fn() }));
jest.mock("@/modals/skillFilesModal/private/api", () => ({ subscribePrivateInvalidation: (clear: () => void) => { mockInvalidate = clear; return () => {}; } }));
const originalFetch = global.fetch;
const ask = showGitHubRunApproval as jest.Mock;
const reference = "p".repeat(43);
const plan = () => ({ reference, nodes: [{ principal: { id: 1, login: "owner" }, generation: 2,
  selection: { vertex_id: "pr", kind: "pr", connection_id: "selected-account", repository: { id: 7, full_name: "owner/private", private: true }, number: 12, operations: ["modify", "close"] } }] });
const request = () => ({ url: "/api/v2/workflows", method: "POST", readBody: () => '{"flow_id":"flow","data":{"nodes":[]}}', headers: { "x-laomedo-csrf": "a".repeat(64) }, currentProfile: () => "owner" });
beforeEach(() => {
  jest.clearAllMocks();
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ ...plan(), expires_in_seconds: 300 }) });
  ask.mockResolvedValue(true);
});
afterEach(() => { global.fetch = originalFetch; });

test("one approval prepares identical run bytes and returns only the request-local plan header", async () => {
  const call = request();
  expect(await githubRunHeaders(call)).toEqual({ "x-laomedo-github-plan": reference });
  expect(global.fetch).toHaveBeenCalledTimes(1);
  const [url, options] = (global.fetch as jest.Mock).mock.calls[0];
  expect(url).toBe("/api/v2/workflows/prepare");
  expect(options.body).toBe(call.readBody());
  expect(options.credentials).toBe("same-origin");
  expect(options.cache).toBe("no-store");
  expect(options.headers).toEqual({ "Content-Type": "application/json", "X-Laomedo-CSRF": call.headers["x-laomedo-csrf"] });
  expect(ask).toHaveBeenCalledTimes(1);
  expect(ask.mock.calls[0][0]).toEqual(plan());
});

test("read-only preparation has no decision and no approval header", async () => {
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ reference: null, nodes: [] }) });
  expect(await githubRunHeaders(request())).toEqual({});
  expect(ask).not.toHaveBeenCalled();
});

test("Cancel refuses dispatch without retrying preparation", async () => {
  ask.mockResolvedValue(false);
  await expect(githubRunHeaders(request())).rejects.toMatchObject({ name: "AbortError" });
  expect(global.fetch).toHaveBeenCalledTimes(1);
});

test("invalidation while waiting for a decision refuses even a late Allow", async () => {
  ask.mockImplementation(async (_plan, signal) => { mockInvalidate(); expect(signal.aborted).toBe(true); return true; });
  await expect(githubRunHeaders(request())).rejects.toMatchObject({ name: "AbortError" });
});

test("expiry dismisses the decision and refuses even a late Allow", async () => {
  jest.useFakeTimers();
  try {
    ask.mockImplementation((_plan, signal: AbortSignal) => new Promise(resolve => {
      signal.addEventListener("abort", () => resolve(true), { once: true });
    }));
    const result = expect(githubRunHeaders(request())).rejects.toMatchObject({ code: "github_node_approval_expired" });
    await jest.advanceTimersByTimeAsync(0);
    expect(ask).toHaveBeenCalledTimes(1);
    await jest.advanceTimersByTimeAsync(300_000);
    await result;
    expect(global.fetch).toHaveBeenCalledTimes(1);
  } finally {
    jest.useRealTimers();
  }
});

test("preparation time counts against the approval lifetime", async () => {
  jest.useFakeTimers();
  try {
    global.fetch = jest.fn().mockImplementation(() => new Promise(resolve => {
      setTimeout(() => resolve({ ok: true, json: async () => ({ ...plan(), expires_in_seconds: 1 }) }), 1_000);
    }));
    const result = expect(githubRunHeaders(request())).rejects.toMatchObject({ code: "github_node_approval_expired" });
    await jest.advanceTimersByTimeAsync(1_000);
    await result;
    expect(ask).not.toHaveBeenCalled();
  } finally {
    jest.useRealTimers();
  }
});

test("profile changes during preparation never open a dialog", async () => {
  let profile = "owner";
  global.fetch = jest.fn().mockImplementation(async () => { profile = "other"; return { ok: true, json: async () => plan() }; });
  await expect(githubRunHeaders({ ...request(), currentProfile: () => profile })).rejects.toMatchObject({ name: "AbortError" });
  expect(ask).not.toHaveBeenCalled();
});

test("an already aborted request never reads its body or prepares", async () => {
  const controller = new AbortController(); controller.abort();
  const readBody = jest.fn();
  await expect(githubRunHeaders({ ...request(), readBody, signal: controller.signal })).rejects.toMatchObject({ name: "AbortError" });
  expect(readBody).not.toHaveBeenCalled(); expect(global.fetch).not.toHaveBeenCalled();
});

test.each([
  { url: "https://other.invalid/api/v2/workflows" }, { url: "/api/v2/workflows/prepare" },
  { url: "/api/v2/workflows/stop" }, { method: "GET" }, { headers: {} },
])("non-run and ordinary requests never inspect bodies or prepare: %j", override => {
  const readBody = jest.fn();
  return expect(githubRunHeaders({ ...request(), ...override, readBody })).resolves.toEqual({}).then(() => {
    expect(readBody).not.toHaveBeenCalled(); expect(global.fetch).not.toHaveBeenCalled();
  });
});

test.each([
  { reference: "bad", nodes: [] }, { reference: null, nodes: plan().nodes },
  { reference, nodes: [{ ...plan().nodes[0], selection: { ...plan().nodes[0].selection, number: null } }] },
  { reference, nodes: [{ ...plan().nodes[0], selection: { ...plan().nodes[0].selection, operations: ["merge"] } }] },
  { reference, nodes: [] }, plan(), { ...plan(), expires_in_seconds: 0 },
])("malformed or unbounded approval refuses without displaying a decision", async value => {
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => value });
  await expect(githubRunHeaders(request())).rejects.toMatchObject({ code: "github_node_authorization_unavailable" });
  expect(ask).not.toHaveBeenCalled();
});

test("preparation errors never expose provider details or retry", async () => {
  global.fetch = jest.fn().mockRejectedValue(Error(`private diagnostic ${reference}`));
  await expect(githubRunHeaders(request())).rejects.toMatchObject({ message: "Unable to review run access. Check GitHub access and run again." });
  expect(global.fetch).toHaveBeenCalledTimes(1);
});

test("settled native configurations lose the plan while retaining retry prevention", () => {
  const headers = { "X-Laomedo-GitHub-Plan": reference, "x-laomedo-csrf": "proof" };
  forgetGitHubRunPlan(headers);
  expect(headers).toEqual({ "x-laomedo-csrf": "proof" });
  const native = new Headers({ "x-laomedo-github-plan": reference, "x-laomedo-csrf": "proof" });
  forgetGitHubRunPlan(native);
  expect(native.has("x-laomedo-github-plan")).toBe(false);
  expect(native.get("x-laomedo-csrf")).toBe("proof");
});
