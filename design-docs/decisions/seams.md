---
title: Written contracts and conformance suites for component seams
summary: Make replacement work visible through observable contracts and independent tests, without building speculative adapters or promising compatibility.
date: 2026-12-11
status: accepted
supersedes: []
superseded_by: ""
decided-by: The platform's owner, approved 11 December 2026
lastmod: 2026-12-11
---

## The decision

A seam is a boundary where one component could be replaced. Backbar records each seam's reference implementation, consumers, contract status and whether replacement is open before 1.0. A closed seam, including the container runtime, is recorded as closed. The register distinguishes no contract, draft contract and suite running; the last requires an executed suite and its evidence.

Each contract is a short list of numbered properties observable from outside the component. Every clause is security, behaviour or budget. Security and behaviour clauses must pass. A budget clause states its workload, host capacity and measured resource or latency limit; it is not assigned an invented number.

Every clause has at least one conformance test, and every test names the clause it checks. CI checks those links in both directions. A suite has one reference adapter: the small amount of glue needed to start the current implementation from neutral fixtures. Stand-ins represent neighbouring services, never the component being tested. Backbar does not build dummy adapters, a plugin system or abstraction layers for hypothetical replacements.

The feedback loop has three requirements. Named deliberately faulty variants must be detected against their named clauses; a surviving variant is a reported coverage gap. Tests observe only the adapter manifest's declared public listeners, permitted fixture-network observations and access-log output. A blindness lint keeps implementation names, configuration reads and administration APIs out of the tests. Each failure states the clause ID, its property, the observed result and a pointer to the reference implementation. That pointer belongs in separate reporting metadata, so diagnostics do not give tests privileged knowledge of the implementation. Results distinguish security, behaviour and budgets, and show a useful progression through routing, TLS, header hygiene, guards, logs and budgets.

The first seam is the incoming reverse proxy. Derive its clauses from the current route renderer, auth contract, network declarations, security model, existing checks and actual log consumers. Caddy is the reference implementation. An echo upstream and a fixed-response identity fixture are its neighbours. The route fixture format stays within the suite; production apps continue to declare their routes as they do today.

Preserve the starting clauses and record every revision with its reason and evidence. If the current implementation fails a chosen property, report the failure. Do not silently weaken the property, alter a fixture to conceal it, or describe static source inspection as a runtime pass. Record unimplemented checks, unknown coverage, suite runtime, detected variants and measured budgets honestly. Existing declared links, privacy-driven log exclusions and header policies require explicit contract treatment rather than undocumented exceptions.

Keep the egress proxy as a separate seam. Identity, mail delivery, backup storage, DNS, the external heartbeat and the server provider are separately recorded; recording them does not claim their suites exist. Extend the capability manifest only through a supported, reviewed schema so the register can identify the exact contract version and the evidence behind a satisfaction claim.

Before 1.0, this is not a compatibility or supported-swap promise. A contract may change with its tests in the same reviewed change. Moving production route declarations to a neutral format is a separate architectural decision for the owner. Report how much current route behavior the fixture format covers before proposing that change.

## Alternatives considered

Speculative adapter layers would add maintenance before a replacement exists. A written contract without tests would leave contributors guessing which change to make next. Tests tied to the reference implementation would measure that implementation rather than the seam. The chosen approach starts with one real reference and makes missing behavior visible.

## The reason

A contributor replacing a component needs a clear account of what the rest of Backbar relies on and evidence that each requirement is met. A small contract and a readable test result provide that guidance without creating another production framework.
