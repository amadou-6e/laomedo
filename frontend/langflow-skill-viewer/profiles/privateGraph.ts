/** Browser admission for graph mutations; the server remains the authority. */
export class PrivateGraphSessionFailure extends Error {
  readonly code = "private_session_required";

  constructor() {
    super("Sign in again to save or run this graph.");
  }
}

export function isGraphMutation(url: string, method: string): boolean {
  const parsed = new URL(url, window.location.origin);
  if (parsed.origin !== window.location.origin) return false;
  const verb = method.toUpperCase();
  return (
    ((verb === "POST" || verb === "PATCH") &&
      (parsed.pathname === "/api/v1/flows" ||
        parsed.pathname.startsWith("/api/v1/flows/"))) ||
    (verb === "POST" &&
      (parsed.pathname === "/api/v2/workflows" ||
        parsed.pathname === "/api/v2/workflows/prepare" ||
        parsed.pathname === "/api/v2/workflows/stop"))
  );
}

/** Concurrent graph actions need independent fresh admission reads, not deduping. */
export function isGraphAdmissionRead(url: string, method: string): boolean {
  const parsed = new URL(url, window.location.origin);
  return parsed.origin === window.location.origin && method.toUpperCase() === "GET" && (
    parsed.pathname === "/api/v1/laomedo/github-connections-capability" ||
    parsed.pathname === "/api/v1/laomedo/private-session"
  );
}

type MetadataReader = (path: string) => Promise<unknown>;
type RequestFailure = { name?: string; code?: string; response?: { status?: number } };

/** No cached proof or mutation retry; identity must survive both metadata reads. */
export async function privateGraphHeaders(
  url: string,
  method: string,
  read: MetadataReader,
  currentProfile: () => string | undefined,
): Promise<Record<string, string>> {
  if (!isGraphMutation(url, method)) return {};
  const profile = currentProfile();
  try {
    let capability: { enabled?: unknown } | null;
    try {
      capability = await read("/api/v1/laomedo/github-connections-capability") as typeof capability;
    } catch (error) {
      // Ordinary Langflow installations do not expose this capability endpoint.
      if ((error as RequestFailure)?.response?.status === 404) return {};
      throw error;
    }
    if (capability?.enabled === false) return {};
    if (capability?.enabled !== true || !profile) {
      throw new PrivateGraphSessionFailure();
    }
    const session = await read("/api/v1/laomedo/private-session") as {
      ready?: unknown; csrf_token?: unknown;
    } | null;
    if (
      currentProfile() !== profile ||
      session?.ready !== true ||
      typeof session.csrf_token !== "string" ||
      !/^[0-9a-f]{64}$/.test(session.csrf_token)
    ) {
      throw new PrivateGraphSessionFailure();
    }
    return { "x-laomedo-csrf": session.csrf_token };
  } catch (error) {
    const failure = error as RequestFailure;
    if (failure?.name === "AbortError" || failure?.code === "ERR_CANCELED") throw error;
    // Never expose native auth responses or retain their request configuration.
    throw new PrivateGraphSessionFailure();
  }
}
