# Native feedback execution

`pr.py` owns native scheduling, the isolated original Agent subgraph, proposal
decoding and the existing Skill-controller feedback integration. It does not
own credentials or approve changes. The PR gateway and host run admission retain
those responsibilities.

`models.py` owns pure PR topology records. `PRFeedbackNode` records identity,
classification and whether static operation/edit inputs exist. `PRFeedbackEdge`
records the actual source/output and target/input handles. `PRFeedbackBinding`
groups the original PR, Agent, return output and independent read-only Skills.
These identities are observations, never authentication or write grants.

`PRFeedbackTopology.from_payload` adapts current JSON handles;
`from_native` adapts an existing native Graph without constructing components.
`binding` is the one topology validator used at both boundaries: it returns an
ordinary eager operation as absence, identifies the exact two-node PR/Agent
cycle, and refuses ambiguous returns, literal-plus-feedback inputs, additional
Agent consumers, unsupported longer cycles and non-independent/editable Skills.
Optional host catalog/output constraints select the private-provider subset;
ordinary configured-host feedback retains its supported component outputs.
`PRFeedbackPolicy` groups those constraints and the host's early static-input
refusal. Native mode leaves literal-plus-feedback routing with the existing
roundtrip so that its structured failed result remains unchanged.

The host may retain a validated binding beside its exact prepared graph. The
binding itself does not start an Agent, reserve a ticket, authorize a change or
alter the worker's job identity. Private feedback stays inactive until its finite
host reservation/apply path and native completion checks are integrated.
