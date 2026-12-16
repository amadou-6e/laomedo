import { createRoot } from "react-dom/client";
import BaseModal from "@/modals/baseModal";
import { Button } from "@/components/ui/button";
import { TooltipProvider } from "@/components/ui/tooltip";
import type { GitHubRunPlan } from "../models";

export default function GitHubRunApprovalDialog({ plan, decide }: {
  plan: GitHubRunPlan; decide: (allowed: boolean) => void;
}) {
  return <TooltipProvider><BaseModal open setOpen={open => { if (!open) decide(false); }} size="medium">
    <BaseModal.Header descriptionClassName="line-clamp-none" description="These targets and operations are allowed only for this run.">
      <span>Allow changes for this run?</span>
    </BaseModal.Header>
    <BaseModal.Content>
      <ul className="my-4 max-h-80 divide-y overflow-auto rounded border">
        {plan.nodes.filter(node => node.selection.operations.length).map(({ principal, selection }) => <li key={selection.vertex_id} className="grid gap-1 px-4 py-3">
          <span className="break-words font-medium">@{principal.login} · {selection.repository.full_name}</span>
          <span>{selection.kind === "pr" ? "PR" : "Issue"} #{selection.number}</span>
          <span className="text-sm text-muted-foreground">
            {selection.operations.map(operation => operation === "modify"
              ? `Modify ${(selection.modify_fields ?? ["title", "body", "labels"]).join(", ")}`
              : "Close").join("; ")}
          </span>
        </li>)}
      </ul>
    </BaseModal.Content>
    <BaseModal.Footer>
      <Button type="button" variant="secondary" ignoreTitleCase autoFocus onClick={() => decide(false)}>Cancel</Button>
      <Button type="button" ignoreTitleCase onClick={() => decide(true)}>Allow and run</Button>
    </BaseModal.Footer>
  </BaseModal></TooltipProvider>;
}

let dismissCurrent: (() => void) | undefined;

/** One visible decision; replacing a prepared plan never approves the old one. */
export function showGitHubRunApproval(plan: GitHubRunPlan, signal: AbortSignal): Promise<boolean> {
  if (signal.aborted) return Promise.resolve(false);
  dismissCurrent?.();
  return new Promise(resolve => {
    const container = document.createElement("div");
    document.body.append(container);
    const root = createRoot(container, {
      onUncaughtError: () => queueMicrotask(() => decide(false)),
    });
    let settled = false;
    const decide = (allowed: boolean) => {
      if (settled) return;
      settled = true;
      signal.removeEventListener("abort", cancel);
      if (dismissCurrent === cancel) dismissCurrent = undefined;
      root.unmount(); container.remove();
      resolve(allowed && !signal.aborted);
    };
    const cancel = () => decide(false);
    dismissCurrent = cancel;
    signal.addEventListener("abort", cancel, { once: true });
    root.render(<GitHubRunApprovalDialog plan={plan} decide={decide} />);
  });
}
