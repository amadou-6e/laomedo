# GitHub REST delivery

`GitHubRestTransport` delivers admitted operations to its configured repository.
`__call__` selects the narrow supported operation. Reads normalize Issue/PR data;
writes preserve confirmed, rejected and uncertain outcomes. Credential suppliers
are host-owned and evaluated for the current connection generation. An Issue/PR
identifier is never authorization. Redirect refusal comes from `laomedo.host.http`.

The default HTTPS opener uses `truststore.SSLContext` to verify certificates and
hostnames through the operating system's trust store. This supports a managed
Windows certificate chain without disabling verification or replacing SSL
process-wide. An explicitly injected opener remains caller-owned.

No transport method silently retries an uncertain write. Pagination, payload and
deadline limits bound reads; response admission remains in the domain contracts.
An explicit credential-owner refusal occurs before that HTTP request is sent and
is a known rejection. An operation with an earlier dispatched write still keeps
its uncertain outcome: in particular, a refused PR label write after a metadata
PATCH cannot be reported as an entirely failed operation or replayed.

`PublicGitHubIssueTransport` in `public.py` is a separate anonymous read-only
delivery path for one explicitly configured public repository. It never supplies
a credential and admits only issue/label reads; every other operation is refused.
It uses the shared no-redirect TLS opener; normal host proxy settings still apply.
