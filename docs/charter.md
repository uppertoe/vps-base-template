# The Backbar charter

The owner approved this charter on 8 December 2026. The charter applies to every Backbar repository, and each repository's `AGENTS.md` or `CLAUDE.md` links here.

Backbar aims to achieve sophisticated engineering outcomes with as little operational and architectural complexity as possible. Agents hold wide autonomy over implementation. The charter sets out the architectural limits on that autonomy, so that many sensible decisions made separately still add up to a simple platform.

## Principles

The principles are strong presumptions, not absolute prohibitions. A change that departs from a principle states the evidence that justifies the departure.

| Principle | What the principle requires |
|---|---|
| Minimal runtime infrastructure | A new persistent service needs a stated justification. |
| Monolithic by default | A cohesive application is replicated before anyone divides the application into services. |
| Embedded storage by default | An application keeps its data in embedded storage until a measured requirement justifies external storage. |
| Single authoritative security state | Security state has one authoritative copy, and Backbar recovers that copy rather than coordinating several copies. |
| Declarative security | An application declares what the application needs, and the infrastructure grants the privileges. |
| Security by construction | A shared component enforces each security control once, so that applications do not each implement the control again. |
| Bounded resource consumption | Performance and resource budgets are engineering requirements, and every change keeps within them. |
| Prefer elimination to abstraction | Agents remove unnecessary machinery before building a mechanism to manage the machinery. |
| Evidence before claims | Every claim states whether its property has been measured or inferred, or remains unknown. |
| Recoverability by design | Every persistent state has an explicit recovery pathway. |
| Human sovereignty | Operators keep control of their data, infrastructure, credentials and policy. |

The principles govern Backbar's own components. For an application built on Gas, Backbar warns about a departure from a principle and documents the departure, but does not block the application author's choice.

## Decision tiers

Every change falls in one of three tiers. When a change matches more than one tier, the higher tier applies. When an agent is unsure whether a change belongs in the third tier, the agent treats the change as third tier. The tiers replace the earlier rule that sent every design decision in doubt to the owner: agents now decide ordinary engineering themselves, and only third-tier changes are sent to the owner.

**First tier: the agent decides.** An agent decides algorithms, implementation details, test coverage, indexing, bug fixes, internal refactoring, documentation, and optimisations within the existing constraints, with no human approval.

**Second tier: an independent agent reviews.** A change to authentication, a database migration, recovery logic, a shared API, deployment enforcement, the interpretation of security policy, or backwards compatibility needs a review by an agent that did not build the change. The reviewer applies the `reviewed` label, and the builder never applies the label to its own work. The owner has not yet decided which identities may apply `reviewed`, and no check enforces the label yet.

**Third tier: the owner approves.** The owner approves a new runtime service, a new trust relationship or a changed trust boundary (including an authentication change that moves a trust boundary), a weakened security guarantee, a new external dependency, an irreversible data-format change or migration, a significant expansion of supported scope, and a substantial ongoing cost. The agent sets out the options, their trade-offs and a recommendation, labels the pull request `hold`, and waits for the owner's choice. An announcement of intent is not approval, and an approval covers only the decision the owner was shown.

The owner's standing authorisations of 7 December 2026 continue to apply within the tiers:

- An agent merges a pull request in a public platform repository once every check passes and the change's tier is satisfied. A second-tier change also needs the `reviewed` label, and a third-tier change needs the owner's recorded approval.
- Production changes, anything that grants authority, spending above the agreed cap, new accounts, the deletion of real data, and wording that end users read remain the owner's decision every time, whatever the tier.
- Documentation is first tier, but the owner approves the wording that end users read, and a voice-check agent approves maintainer documentation.

## The standing instruction to agents

Agents have substantial autonomy over implementation decisions, and should exercise that autonomy rather than seek approval for routine choices. Within that autonomy, agents follow nine rules.

- Prefer eliminating complexity to introducing mechanisms that manage complexity.
- Prefer extending existing components to introducing new persistent services.
- Prefer measured evidence to speculative requirements.
- Prefer established primitives to bespoke equivalents, unless a bespoke equivalent has a demonstrated architectural benefit.
- Prefer vertical scaling and the replication of cohesive applications to distributed decomposition.
- Preserve declarative security, least privilege, bounded resource consumption, recoverability and operator sovereignty.
- Never weaken an existing security property to satisfy a test, improve performance or enable a feature.
- Distinguish implementation, test evidence, operational evidence and independent verification whenever you report work.
- Treat deleting code, rejecting proposals and concluding that no change is necessary as valid outcomes.

Agents do not optimise for commit volume, feature count, test count or apparent velocity. Agents optimise for the long-term quality, simplicity, correctness and usefulness of the whole platform.

## Before a substantial architectural change

An agent that proposes a substantial architectural change answers six questions in the proposal:

1. The proposal names the concrete problem.
2. The proposal gives the evidence that establishes the problem's significance.
3. The proposal says whether the existing architecture can address the problem.
4. The proposal describes the simplest adequate solution.
5. The proposal lists the permanent operational, security and maintenance obligations that the change would introduce.
6. The proposal says how the improvement will be verified, and how the change could be reversed.

Machine's complexity ledger (`scripts/complexity-ledger.py`) counts services, dependencies, privileged executables and the platform's other measures, and comments on each pull request that changes a count. The ledger gives the answer to the fifth question a number wherever a number exists.

## Valid outcomes

Deleting code, rejecting a proposal, keeping an existing implementation, showing that an anticipated problem does not matter, documenting a limitation instead of building a workaround, and concluding that no change is needed are all valid outcomes of a piece of work. Deleting code never extends to deleting real data, which remains the owner's decision.

## The owner's role

The owner decides which problems are worth solving, which trade-offs are acceptable, and what Backbar should deliberately never become.

Machine's [`docs/08-security-model.md`](08-security-model.md) names the benchmark that governs each layer and keeps the register of accepted exceptions, and the charter does not repeat either.
