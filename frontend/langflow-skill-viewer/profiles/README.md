# Local profile entry

`privateGraph.ts` obtains a fresh private-session CSRF proof for same-origin
Flow POST/PATCH and workflow POST requests. The pinned Axios and fetch adapters
call it before dispatch; GETs, other services and ordinary backends retain their
existing behavior. A profile change, missing lease or uncertain capability
refuses dispatch without replaying a mutation. Proofs remain request-local;
neither native cookies nor provider credentials are read by this helper.
The app initializer publishes the validated session user to the native auth
store before marking the browser authenticated. The graph adapters can then
bind requests to that profile after a full navigation, including a GitHub return.
New flows in the catalog-only runtime start with MCP publication disabled.
The host continues to reject requests that attempt to publish a flow there.
The same guard covers workflow preparation. For actual workflow POSTs, both
native transports then call the GitHub-owned run approval adapter with the exact
body and request-local admission. Preparation cannot recursively prepare itself.
No confirmation header is accepted from a caller or retained in settled Axios
configurations; rejecting a dialog never reaches the native Run dispatch.
`isGraphAdmissionRead` exempts only the two same-origin metadata GETs from the
native duplicate-request guard, so simultaneous save and run actions each obtain
fresh admission. It neither suppresses nor deduplicates graph mutations.

`ProfileEntryGate` selects the profile UI only when the backend explicitly enables
it. The existing login/signup remain available unchanged in ordinary previews.
`ProfileEntry` owns picker, creation, PIN entry and uncertain-result states from
the canonical local-profiles Draw.io. `api.ts` calls existing upstream login and
checks the authenticated identity before restoring the cookie session in a fresh
document. This discards old query/mutation/store callbacks on profile entry. It does
not store PINs, mint tokens or introduce another authentication protocol.

For local debugging only, build with `VITE_LAOMEDO_DEBUG_PIN_INPUT=true` to make
the visually masked PIN fields selectable and copyable by browser automation.
This requires a browser supporting `-webkit-text-security`; other browsers keep
password fields. The screen announces this mode. Normal builds use password fields. Do not use a
debug build where a browser extension or another observer should not read PINs.

The pinned upstream auth-guard adapter preserves the full same-site path, query
and fragment in its encoded login return URL. Revalidating a cookie on reload
must not drop the assistant conversation identity or other route parameters.
SessionRedirect tests exercise the actual patched guard, not a separate helper.

Failures use the shared catalogue; profile forms show plain explanations without technical diagnostics. Unknown save outcomes
require checking the list; they never automatically retry creation. A forgotten
PIN blocks that profile; the first release has no PIN recovery or deletion.
Private-session revocation remains a dependency on #259 before private access.

The overlay is source code, not evidence that the real user stories work. Build,
unit checks, real browser paths and final owner inspection remain separate gates.

Tabs in one browser context share a cookie session. `ProfileSessionSync` announces
confirmed context changes without credentials and replaces other documents so
old requests cannot populate a new profile's stores. Independent simultaneous
profiles require separate browser contexts. Actual cross-tab behavior remains
unverified until the real browser stories pass.

The pinned upstream fetch interceptor mutates request headers. Every profile API
request supplies a mutable header record, including GETs. The owned header tests
cover that browser-observed contract and project session data to safe identity.
Entry cards use a viewport-bound scroll container because the native canvas page
has a larger minimum width; that canvas constraint must not clip profile forms.

`ProfileIdentityMutationGate` uses the existing native password-form seam and
wraps the profile-picture editor. Profile mode does not offer identity mutation
controls that its backend refuses; ordinary preview mode retains those editors.
A failed capability check never exposes a blocked editor.

Profile name buttons opt out of the native Button's title-case conversion so
the picker preserves the exact stored name. The sign-out notice offers an
accessible Close control during waiting and failure; closing dismisses the
notice only and never claims to cancel a request or confirm sign-out.

Picker rows use decorative initials avatars, left-aligned names and chevrons;
a divider separates the secondary Create profile action. Field-specific catalogue
errors use aria-invalid/aria-describedby. ProfileEntry clears local validation
feedback when fields change and previous-screen errors on picker navigation.
Shared catalogue copy uses plain entry guidance; authentication and uncertain
save/sign-out recovery paths remain unchanged.

The PIN-entry screen uses Log in and a heading-level back arrow labelled Back to profiles; the existing back handler clears PINs and pending requests still disable navigation.

PIN-entry rejection says Login failed, including local format refusal; six-digit creation guidance remains confined to registration validation. Server rejection retains the existing profile_pin_rejected code.
