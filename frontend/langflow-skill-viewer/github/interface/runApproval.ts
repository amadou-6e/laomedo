import { subscribePrivateInvalidation } from "@/modals/skillFilesModal/private/api";
import { showGitHubRunApproval } from "./GitHubRunApprovalDialog";
import type { GitHubRunPlan } from "../models";

export class GitHubRunApprovalFailure extends Error {
  readonly code: string;

  constructor(expired = false) {
    super(expired
      ? "Run approval expired. Start the run again to review access."
      : "Unable to review run access. Check GitHub access and run again.");
    this.code = expired ? "github_node_approval_expired" : "github_node_authorization_unavailable";
  }
}

function parsePlan(value: any): GitHubRunPlan {
  if (!value || !Array.isArray(value.nodes)) throw new GitHubRunApprovalFailure();
  if (value.reference === null && !value.nodes.length) return { reference: null, nodes: [] };
  if (typeof value.reference !== "string" || !/^[A-Za-z0-9_-]{43}$/.test(value.reference)) throw new GitHubRunApprovalFailure();
  const integer = (value: unknown) => Number.isSafeInteger(value) && (value as number) > 0;
  const nodes = value.nodes.map((node: any) => {
    const selected = node?.selection;
    if (!selected || !["issue", "pr"].includes(selected.kind) || typeof selected.vertex_id !== "string" || !selected.vertex_id ||
      typeof selected.connection_id !== "string" || !selected.connection_id ||
      !integer(node.generation) || !integer(node.principal?.id) || typeof node.principal?.login !== "string" || !node.principal.login || node.principal.login.length > 100 ||
      !integer(selected.repository?.id) || typeof selected.repository?.full_name !== "string" || !/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(selected.repository.full_name) || typeof selected.repository.private !== "boolean" ||
      !Array.isArray(selected.operations) || selected.operations.some((operation: unknown) => operation !== "modify" && operation !== "close") || new Set(selected.operations).size !== selected.operations.length ||
      (selected.modify_fields != null && (!Array.isArray(selected.modify_fields) || !selected.modify_fields.length ||
        selected.modify_fields.some((field: unknown) => field !== "title" && field !== "body" && field !== "labels") ||
        new Set(selected.modify_fields).size !== selected.modify_fields.length || !selected.operations.includes("modify"))) ||
      (selected.number !== null && !integer(selected.number)) || (selected.operations.length && !integer(selected.number))) throw new GitHubRunApprovalFailure();
    return {
      principal: { id: node.principal.id, login: node.principal.login }, generation: node.generation,
      selection: { vertex_id: selected.vertex_id, connection_id: selected.connection_id, kind: selected.kind, modify_fields: selected.modify_fields,
        repository: { id: selected.repository.id, full_name: selected.repository.full_name, private: selected.repository.private },
        number: selected.number, operations: [...selected.operations] },
    };
  });
  if (!nodes.some(node => node.selection.operations.length) || new Set(nodes.map(node => node.selection.vertex_id)).size !== nodes.length) throw new GitHubRunApprovalFailure();
  return { reference: value.reference, nodes };
}

/** Prepare the same bytes that will be sent to Run. Never submit Run here. */
export async function githubRunHeaders(request: {
  url: string; method: string; readBody: () => unknown | Promise<unknown>; headers: Record<string, string>;
  signal?: AbortSignal; currentProfile: () => string | undefined;
}): Promise<Record<string, string>> {
  const url = new URL(request.url, window.location.origin);
  if (url.origin !== window.location.origin || url.pathname !== "/api/v2/workflows" || request.method.toUpperCase() !== "POST" || !request.headers["x-laomedo-csrf"]) return {};
  const owner = request.currentProfile();
  if (!owner) throw new GitHubRunApprovalFailure();
  const controller = new AbortController();
  const cancel = () => controller.abort();
  if (request.signal?.aborted) cancel();
  else request.signal?.addEventListener("abort", cancel, { once: true });
  const unsubscribe = subscribePrivateInvalidation(cancel);
  let timer: ReturnType<typeof setTimeout> | undefined;
  let expiresAt: number | undefined;
  try {
    if (controller.signal.aborted) throw new DOMException("Run cancelled.", "AbortError");
    const payload = await request.readBody();
    const body = typeof payload === "string" ? payload : JSON.stringify(payload);
    if (!body) throw new GitHubRunApprovalFailure();
    if (controller.signal.aborted || request.currentProfile() !== owner) throw new DOMException("Run cancelled.", "AbortError");
    const preparationStartedAt = performance.now();
    timer = setTimeout(cancel, 45000);
    const response = await fetch("/api/v2/workflows/prepare", {
      method: "POST", credentials: "same-origin", cache: "no-store", signal: controller.signal,
      headers: { "Content-Type": "application/json", "X-Laomedo-CSRF": request.headers["x-laomedo-csrf"] }, body,
    });
    if (!response.ok) throw new GitHubRunApprovalFailure();
    const bodyReply = await response.json();
    const plan = parsePlan(bodyReply);
    clearTimeout(timer); timer = undefined;
    if (controller.signal.aborted || request.currentProfile() !== owner) throw new DOMException("Run cancelled.", "AbortError");
    if (plan.reference === null) return {};
    const lifetimeMs = bodyReply.expires_in_seconds * 1_000;
    if (!Number.isSafeInteger(bodyReply.expires_in_seconds) || lifetimeMs <= 0 || lifetimeMs > 2_147_483_647) throw new GitHubRunApprovalFailure();
    expiresAt = preparationStartedAt + lifetimeMs;
    const timeRemaining = expiresAt - performance.now();
    if (timeRemaining <= 0) throw new GitHubRunApprovalFailure(true);
    timer = setTimeout(cancel, Math.ceil(timeRemaining));
    if (!await showGitHubRunApproval(plan, controller.signal) || controller.signal.aborted || request.currentProfile() !== owner || performance.now() >= expiresAt) throw new DOMException("Run cancelled.", "AbortError");
    return { "x-laomedo-github-plan": plan.reference };
  } catch (failure) {
    if (expiresAt !== undefined && performance.now() >= expiresAt) throw new GitHubRunApprovalFailure(true);
    if (controller.signal.aborted || (failure as Error)?.name === "AbortError") throw new DOMException("Run cancelled.", "AbortError");
    throw new GitHubRunApprovalFailure();
  } finally {
    clearTimeout(timer); unsubscribe();
    request.signal?.removeEventListener("abort", cancel);
  }
}

/** Keep one-use references out of native response/error configurations. */
export function forgetGitHubRunPlan(headers: any): void {
  if (!headers) return;
  if (typeof headers.delete === "function") headers.delete("x-laomedo-github-plan");
  else for (const key of Object.keys(headers)) if (key.toLowerCase() === "x-laomedo-github-plan") delete headers[key];
}
