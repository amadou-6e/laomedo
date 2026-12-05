# GitHub inspection boundary

`runApproval.ts` prepares the exact native workflow request before dispatch and
validates the returned credential-free plan. Read-only runs bypass the dialog;
write bounds use `GitHubRunApprovalDialog.tsx` and its existing native modal/button
primitives. Cancel, abort, profile invalidation and changed identity refuse Run.
The reference stays in request-local memory and the exact Run header, never a URL,
graph, browser storage or error diagnostics. Native Axios removes that header from
settled response/error configurations. A new write dialog replaces the prior
unconfirmed dialog, matching the broker's same-lease plan supersession.

`privateNodeRequest` in `api.ts` sends typed selected-account Issue/PR reads to
the shared private-node route. Wire selectors live in `../models.ts`; renderers
do not own credential/session request handling. It obtains the current private
CSRF admission, preserves cancellation, and exposes only fixed failure text.

The Issue labels mode in `GitHubAccountControls.tsx` uses the repository's private
discovery response and the native Popover, Button and Checkbox primitives. Label
options live only in component state. Graphs retain selected filters, never the
available label list; changing filters clears the dependent target. Invalidation
aborts discovery, clears label options and requires an explicit refresh.

`describeGitHubInspectionFailure` admits only declared API code slots, retains safe machine diagnostics through the shared presenter, and supplies a read-only domain fallback. `GitHubInspectionError` renders the shared explanation and subtle diagnostic copy icon. It does not fetch, authorize or retry. Issue/PR viewers own their selected identity, request cancellation and explicit Refresh control.

`githubBuildFailure` projects failed or uncertain GitHub operation output into an
unsuccessful node build. `githubRunFailure` summarizes only the current run's
executed nodes, so a terminal stream event cannot replace a failed operation with
a success banner. The integration covers streamed, background and legacy build
events; it preserves output data and never dispatches or retries an operation.
