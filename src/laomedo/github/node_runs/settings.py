"""Fixed saved-account run bounds; not model-turn or verification budgets."""

# Lifetime of a prepared, unconfirmed approval plan in seconds.
GITHUB_NODE_APPROVAL_SECONDS = 300
# Unconfirmed write plans retained per owner, not a shared execution budget.
# A new plan replaces only that owner's pending write plan on the same lease.
# Trusted immediate read admission does not consume this browser allowance.
GITHUB_NODE_PENDING_PER_OWNER_LIMIT = 32

# One current-proof lookup for an already admitted write, bounded by its job too.
GITHUB_NODE_OPERATION_AUTHORIZATION_SECONDS = 15

# Mediation's fixed maximum lease; each renewal is also capped by the actual job.
GITHUB_NODE_GRANT_SECONDS = 60
# Cadence leaves room to verify current authority within the fixed lease lifetime.
GITHUB_NODE_GRANT_RENEW_SECONDS = 20
# Stable broker scope retired at startup, distinct from its per-process identity.
GITHUB_NODE_LEASE_SCOPE = "laomedo-github-node-runs"
