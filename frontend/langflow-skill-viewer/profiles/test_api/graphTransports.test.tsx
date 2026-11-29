import "whatwg-fetch";
import { cleanup, render } from "@testing-library/react";
import { AxiosError } from "axios";
import * as fetchIntercept from "fetch-intercept";
import { firstValueFrom } from "rxjs";
import { ApiInterceptor, api } from "@/controllers/API/api";
import { createWorkflowAgent } from "@/controllers/API/agui/run-agent";
import { withTransientErrorRetry } from "@/controllers/API/services/request-processor";
import useAuthStore from "@/stores/authStore";

jest.mock("fetch-intercept", () => ({ register: jest.fn(() => () => {}) }));
jest.mock("@/controllers/API/queries/auth", () => ({
  useLogout: () => ({ mutate: jest.fn() }),
  useRefreshAccessToken: () => ({ mutateAsync: jest.fn() }),
}));

/** Real patched native interceptors and retry owner; no browser/network acceptance. */
describe("native graph transports", () => {
  const originalAdapter = api.defaults.adapter;
  const proof = "b".repeat(64);
  let mutations: number;
  let admissionReady: boolean;

  beforeEach(() => {
    jest.clearAllMocks();
    localStorage.clear();
    mutations = 0;
    admissionReady = true;
    useAuthStore.setState({ userData: { id: "profile-a" } as any, autoLogin: false });
    api.defaults.adapter = async config => {
      let data;
      if (config.url?.endsWith("github-connections-capability")) data = { enabled: true };
      else if (config.url?.endsWith("private-session")) data = { ready: admissionReady, csrf_token: proof };
      else {
        mutations++;
        expect(config.headers.get("x-laomedo-csrf")).toBe(proof);
        data = {};
      }
      return { data, status: 200, statusText: "OK", headers: {}, config };
    };
    render(<ApiInterceptor />);
  });

  afterEach(() => {
    cleanup();
    api.defaults.adapter = originalAdapter;
  });

  it("adds admission before native Flow saves and refuses dispatch without it", async () => {
    await api.patch("/api/v1/flows/flow-a", { name: "Updated" });
    expect(mutations).toBe(1);
    admissionReady = false;
    await expect(api.post("/api/v1/flows/", {})).rejects.toMatchObject({ code: "private_session_required" });
    expect(mutations).toBe(1);
  });

  it("admits simultaneous saves without cancelling their session metadata as duplicates", async () => {
    await Promise.all([
      api.patch("/api/v1/flows/flow-a", { name: "A" }),
      api.patch("/api/v1/flows/flow-b", { name: "B" }),
    ]);
    expect(mutations).toBe(2);
  });

  it("preserves a Request body through the actual fetch-intercept dependency", async () => {
    const request = (fetchIntercept.register as jest.Mock).mock.calls[0][0].request;
    const originalFetch = global.fetch;
    const send = jest.fn(async () => ({} as Response));
    global.fetch = send;
    const actual = jest.requireActual("fetch-intercept");
    const unregister = actual.register({ request });
    try {
      await global.fetch(new Request(window.location.origin + "/api/v2/workflows", {
        method: "POST", body: JSON.stringify({ flow_id: "flow-a" }),
        headers: { "Content-Type": "application/json" },
      }));
      expect(send).toHaveBeenCalledTimes(1);
      const received = send.mock.calls[0][0] as Request;
      expect(received.headers.get("x-laomedo-csrf")).toBe(proof);
      expect(received.headers.get("Content-Type")).toBe("application/json");
      expect(await received.text()).toBe(JSON.stringify({ flow_id: "flow-a" }));
    } finally {
      unregister();
      global.fetch = originalFetch;
    }
  });

  it("adds a fresh proof to the installed fetch workflow interceptor with mutable headers", async () => {
    const request = (fetchIntercept.register as jest.Mock).mock.calls[0][0].request;
    const [, config] = await request("/api/v2/workflows", {
      method: "POST", headers: new Headers({ "Content-Type": "application/json" }),
    });
    expect(config.headers).toEqual(expect.objectContaining({
      "content-type": "application/json", "x-laomedo-csrf": proof,
    }));
    expect(config.headers).not.toBeInstanceOf(Headers);
    expect(mutations).toBe(0);
    admissionReady = false;
    await expect(request("/api/v2/workflows", { method: "POST" }))
      .rejects.toMatchObject({ code: "private_session_required" });
  });

  it("never replays a private Flow mutation on 401, 500 or an unknown network result", async () => {
    const metadataAdapter = api.defaults.adapter as Function;
    for (const status of [401, 500, undefined]) {
      localStorage.clear();
      let calls = 0;
      api.defaults.adapter = async config => {
        if (config.url?.includes("/laomedo/")) return metadataAdapter(config);
        calls++;
        const response = status === undefined ? undefined : {
          status, data: {}, headers: {}, config, statusText: "Refused",
        };
        throw new AxiosError("Mutation failed", "ERR_NETWORK", config, {}, response);
      };
      await expect(withTransientErrorRetry(() => api.patch("/api/v1/flows/flow-a", {}))())
        .rejects.toBeInstanceOf(AxiosError);
      expect(calls).toBe(1);
    }
  });

  it("does not resubmit a workflow through the actual native AG-UI agent after failure", async () => {
    const originalFetch = global.fetch;
    try {
      for (const status of [401, 500, undefined]) {
        const send = jest.fn(async () => {
          if (status === undefined) throw new Error("Unknown network outcome");
          return new Response("Run refused", { status });
        });
        global.fetch = send;
        const agent = createWorkflowAgent({ body: {
          flow_id: "flow-a", input_value: "", mode: "stream", stream_protocol: "agui",
        } });
        await expect(firstValueFrom(agent.run({
          threadId: "", runId: "", state: {}, messages: [], tools: [], context: [], forwardedProps: {},
        }))).rejects.toBeInstanceOf(Error);
        expect(send).toHaveBeenCalledTimes(1);
      }
    } finally {
      global.fetch = originalFetch;
    }
  });
});
