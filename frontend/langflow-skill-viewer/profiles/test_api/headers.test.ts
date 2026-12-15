import { enterProfile, profileMode, readProfileSession, renewProfileSession } from "../api";

// Internal regressions for a browser-observed integration failure; not acceptance.
describe("profile requests through Langflow's locale interceptor", () => {
	const originalFetch = global.fetch;
	const originalHeaders = global.Headers;
	const timeoutDescriptor = Object.getOwnPropertyDescriptor(
		AbortSignal,
		"timeout",
	);

	beforeEach(() => {
		global.Headers = jest.fn(
			(input) => new Map(Object.entries(input || {})),
		) as unknown as typeof Headers;
		Object.defineProperty(AbortSignal, "timeout", {
			configurable: true,
			value: () => new AbortController().signal,
		});
	});
	afterEach(() => {
		global.fetch = originalFetch;
		global.Headers = originalHeaders;
		if (timeoutDescriptor)
			Object.defineProperty(AbortSignal, "timeout", timeoutDescriptor);
		else delete (AbortSignal as any).timeout;
	});

	function intercepted(body: unknown) {
		global.fetch = jest.fn(async (_url, options) => {
			// This is the actual pinned interceptor's previously failing contract.
			(options!.headers as Record<string, string>)["Accept-Language"] = "en";
			return {
				ok: true,
				json: async () => body,
				headers: { get: () => null },
			} as unknown as Response;
		});
	}

	it("classifies an incorrect PIN as a login rejection without fetching a session", async () => {
        global.fetch = jest.fn(async () => ({ status: 401 }) as Response);
        await expect(enterProfile({ id: "work", name: "Work" }, "012345"))
            .rejects.toMatchObject({ code: "profile_pin_rejected" });
        expect(global.fetch).toHaveBeenCalledTimes(1);
    });

	it("supplies mutable headers even for a plain GET", async () => {
		intercepted({ enabled: false });
		await expect(profileMode()).resolves.toBe(false);
		expect(global.fetch).toHaveBeenCalledWith(
			"/api/v1/laomedo/profile-mode",
			expect.objectContaining({ headers: { "Accept-Language": "en" } }),
		);
	});

	it("checks the session through the same contract and projects safe identity only", async () => {
		intercepted({
			authenticated: true,
			user: { id: "profile-id" },
			store_api_key: "must-not-escape",
		});
		const result = await readProfileSession();
		expect(result).toEqual({ authenticated: true, profileId: "profile-id" });
		expect(JSON.stringify(result)).not.toContain("must-not-escape");
	});

	it("renews the profile cookie without reading or replaying the refresh response body", async () => {
		const body = jest.fn();
		intercepted({ enabled: true });
		jest.mocked(global.fetch).mockResolvedValueOnce({
			ok: true,
			json: async () => ({ enabled: true }),
		} as Response).mockResolvedValueOnce({ ok: true, json: body } as unknown as Response);
		await expect(renewProfileSession()).resolves.toBe(true);
		expect(global.fetch).toHaveBeenNthCalledWith(2, "/api/v1/refresh", expect.objectContaining({
			method: "POST",
			credentials: "same-origin",
		}));
		expect(jest.mocked(global.fetch).mock.calls[1][1]?.body).toBeUndefined();
		expect(body).not.toHaveBeenCalled();
	});

	it.each([401, 409])("honors a refused cookie renewal (%d)", async (status) => {
		global.fetch = jest.fn()
			.mockResolvedValueOnce({ ok: true, json: async () => ({ enabled: true }) })
			.mockResolvedValueOnce({ ok: false, status });
		await expect(renewProfileSession()).resolves.toBe(false);
		expect(global.fetch).toHaveBeenCalledTimes(2);
	});

	it("does not refresh an ordinary Langflow session", async () => {
		intercepted({ enabled: false });
		await expect(renewProfileSession()).resolves.toBe(false);
		expect(global.fetch).toHaveBeenCalledTimes(1);
	});
});
