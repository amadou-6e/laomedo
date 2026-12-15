/** Graph-node fields consumed by GitHub viewer selection adapters. */
import type { VertexBuildTypeAPI } from "@/types/api";

export type NodeTemplate = Record<string, { value?: unknown }> | undefined;

export type GitHubNodeKind = "issue" | "pr";
export type GitHubTargetChoice = {
  number: number;
  choice: string;
  state?: string;
  labels?: string[];
};

/** Broker-projected run bounds, never a reusable GitHub credential. */
export type GitHubRunPlan = {
  reference: string | null;
  nodes: {
    principal: { id: number; login: string };
    generation: number;
    selection: {
      vertex_id: string;
      kind: GitHubNodeKind;
      connection_id: string;
      repository: { id: number; full_name: string; private: boolean };
      number: number | null;
      operations: ("modify" | "close")[];
      modify_fields?: ("title" | "body" | "labels")[] | null;
    };
  }[];
};

/** Read selectors only; the server derives owner, consent and credential access. */
export type PrivateGitHubNodeRead = {
  connection_id: string;
  repository_url: string;
  labels: string[];
  number?: number;
} & (
  | { kind: "issue"; state: "open" | "closed" | "all" }
  | { kind: "pr"; state: "open" | "closed" | "merged" | "all" }
);

/** Only the executed graph records needed to project a GitHub outcome. */
export type GitHubBuildState = {
  nodes: { id: string; data?: { type?: string } }[];
  flowPool: Record<string, VertexBuildTypeAPI[]>;
};
