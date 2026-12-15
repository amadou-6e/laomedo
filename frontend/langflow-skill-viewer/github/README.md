# GitHub frontend

`issues/` and `pull_requests/` own identity-preserving read-only viewers. Each leaf separates wire models, selection/link helpers and rendering. The leaf index is the upstream modal interface. `models.ts` owns the graph-node template shape; inspection snapshots remain feature-owned. Deployment preserves this tree under modals/github.

`interface/` owns read-error admission and shared descriptive presentation. The installer deploys this whole feature tree; viewers do not depend on Skill-owned modules.

`interface/GitHubAccountControls.tsx` owns the common Issue/PR connection and
private target selectors. It lists only current-profile connection metadata,
clears dependent fields on connection changes, and keeps private titles in
component state rather than graph definitions. Refresh explicitly revalidates
access. Invalidation aborts requests and rejects late responses before they can
restore account names or private choices. `models.ts` owns discovery wire types;
the existing node-specific selection adapters keep inspection identities exact.

`selection.ts` distinguishes the explicit `host` choice from saved-account IDs.
An empty choice stays unselected even when the host service is configured. Access
invalidation and transient refresh failures purge fetched private data while
retaining the configured numeric target. Successful discovery clears a target
only when it is absent, or when the selected account cannot access its repository.
The empty editor prompt does not change execution defaults: as confirmed by the
owner, a blank value retains the existing host/public path. A nonempty saved
account selection never falls back to either path.

`interface/GitHubRunApprovalDialog.tsx` renders the decision in a separate
React root with the tooltip context required by the native modal. Closing,
aborting, or failing to render the dialog declines the pending run.
The workflow preparation response supplies the lifetime of a write approval.
The browser measures it from the start of preparation and closes the decision
at expiry. The broker still validates the plan when it receives a run.
