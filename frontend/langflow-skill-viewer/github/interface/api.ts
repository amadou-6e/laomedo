import type { GitHubNodeKind, PrivateGitHubNodeRead } from "../models";

/** Configuration metadata only. A configured host service is not a saved account. */
export async function nodeConnectionCapabilities(kind: GitHubNodeKind) {
  try {
    const response = await fetch("/api/v1/laomedo/github-connections-capability", {
      headers: {}, credentials: "same-origin", cache: "no-store",
    });
    const value = response.ok ? await response.json() : null;
    return { enabled: value?.enabled === true, host: value?.host_connections?.[kind] === true };
  } catch { return { enabled: false, host: false }; }
}

/** Private browser reads never authorize a graph run or a GitHub modification. */
export async function privateNodeRequest(
  action: "discover" | "inspect",
  selection: PrivateGitHubNodeRead,
  signal?: AbortSignal,
) {
  const admission = await fetch("/api/v1/laomedo/private-session", {
    headers: {}, credentials: "same-origin", cache: "no-store", signal,
  });
  if (!admission.ok) throw Error("Account session unavailable");
  const session = await admission.json().catch(() => null);
  if (!session?.ready || typeof session.csrf_token !== "string") {
    throw Error("Account session unavailable");
  }
  const response = await fetch(`/api/v1/laomedo/private-github-nodes/${action}`, {
    method: "POST", credentials: "same-origin", cache: "no-store", signal,
    headers: { "Content-Type": "application/json", "X-Laomedo-CSRF": session.csrf_token },
    body: JSON.stringify(selection),
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    if (body?.code === "github_repository_access_unconfirmed") {
      throw Error("GitHub could not confirm repository access. Review this account in Settings.");
    }
    if (body?.code === "private_session_required") throw Error("Sign in again to use this account.");
    throw Error("Account or repository access unavailable");
  }
  return response.json().catch(() => { throw Error("GitHub response unavailable"); });
}
