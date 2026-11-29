# Account-scoped pull request reads

`PrivatePullRequestSelection` identifies a connected account and a repository; `PrivatePullRequestRead` also identifies a pull request. `PrivatePullRequestResult` carries the read result and the authorization that must be checked before release.

`PrivatePullRequestAccess.discover()` lists pull requests after verifying the current profile, account and repository consent. `read()` obtains one pull request under the same checks. Both revalidate the authorization before returning. These methods do not authorize writes or graph execution.

Both response checks use the connection service's public `commit_exclusive()`
boundary. Consumers never access its journal or lock directly; graph bindings
resolve consented repository metadata through `selected_repository()` before
calling this capability.
