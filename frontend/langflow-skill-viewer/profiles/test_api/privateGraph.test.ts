import { isGraphMutation, privateGraphHeaders } from "../privateGraph";

describe("graph mutation admission", () => {
  const proof = "a".repeat(64);
  const owner = () => "profile-a";

  it.each([
    ["/api/v1/flows/", "POST"],
    ["/api/v1/flows/123?version=2", "PATCH"],
    ["/api/v2/workflows", "POST"],
    ["/api/v2/workflows/prepare", "POST"],
    ["/api/v2/workflows/stop", "POST"],
  ])("admits %s %s only with a fresh live proof", async (url, method) => {
    const read = jest.fn()
      .mockResolvedValueOnce({ enabled: true })
      .mockResolvedValueOnce({ ready: true, csrf_token: proof });
    await expect(privateGraphHeaders(url, method, read, owner))
      .resolves.toEqual({ "x-laomedo-csrf": proof });
    expect(read.mock.calls.map(([path]) => path)).toEqual([
      "/api/v1/laomedo/github-connections-capability", "/api/v1/laomedo/private-session",
    ]);
  });

  it.each([
    ["https://external.example/api/v1/flows/", "POST"],
    ["//external.example/api/v2/workflows", "POST"],
    ["/api/v1/flows/123", "GET"],
    ["/api/v1/flows-other", "POST"],
    ["/api/v2/workflows/other", "POST"],
    ["/api/v1/login", "POST"],
    ["/api/v2/workflows", "DELETE"],
  ])("never probes or attaches proofs to %s %s", async (url, method) => {
    const read = jest.fn();
    expect(isGraphMutation(url, method)).toBe(false);
    await expect(privateGraphHeaders(url, method, read, owner)).resolves.toEqual({});
    expect(read).not.toHaveBeenCalled();
  });

  it("preserves ordinary backends only on explicit disabled or missing capability", async () => {
    for (const read of [
      jest.fn().mockResolvedValue({ enabled: false }),
      jest.fn().mockRejectedValue({ response: { status: 404 } }),
    ]) {
      await expect(privateGraphHeaders("/api/v1/flows/", "POST", read, owner)).resolves.toEqual({});
      expect(read).toHaveBeenCalledTimes(1);
    }
  });

  it.each([
    null, { ready: false, csrf_token: proof }, { ready: true },
    { ready: true, csrf_token: "not-a-proof" },
  ])("refuses an unavailable or malformed private session", async session => {
    const read = jest.fn().mockResolvedValueOnce({ enabled: true }).mockResolvedValueOnce(session);
    await expect(privateGraphHeaders("/api/v2/workflows", "POST", read, owner))
      .rejects.toMatchObject({ code: "private_session_required" });
    expect(read).toHaveBeenCalledTimes(2);
  });

  it("refuses profile switching during asynchronous metadata admission", async () => {
    let profile = "profile-a";
    const read = jest.fn().mockResolvedValueOnce({ enabled: true }).mockImplementationOnce(async () => {
      profile = "profile-b";
      return { ready: true, csrf_token: proof };
    });
    await expect(privateGraphHeaders("/api/v1/flows/123", "PATCH", read, () => profile))
      .rejects.toMatchObject({ code: "private_session_required" });
  });

  it("does not surface response bodies, retry failures, or turn cancellation into login failure", async () => {
    const read = jest.fn().mockRejectedValue({ response: { status: 503, data: "private diagnostic" } });
    await expect(privateGraphHeaders("/api/v2/workflows", "POST", read, owner))
      .rejects.toMatchObject({ code: "private_session_required", message: "Sign in again to save or run this graph." });
    expect(read).toHaveBeenCalledTimes(1);
    const aborted = { name: "AbortError" };
    read.mockRejectedValue(aborted);
    await expect(privateGraphHeaders("/api/v2/workflows", "POST", read, owner)).rejects.toBe(aborted);
  });

  it.each([undefined, null, {}, { enabled: "true" }])("fails closed on ambiguous capability", async value => {
    const read = jest.fn().mockResolvedValue(value);
    await expect(privateGraphHeaders("/api/v1/flows/", "POST", read, owner))
      .rejects.toMatchObject({ code: "private_session_required" });
  });
});
