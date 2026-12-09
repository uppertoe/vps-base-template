---
title: "BEP 0001: Backbar enhancement proposals"
summary: "A numbered proposal for how Backbar's agents take in, shape, discuss and decide a feature request, reusing the charter, the placement record and the decision records."
number: 1
status: proposed
date: 2026-12-09
contact: The agent that shaped this proposal
decided-by: ""
supersedes: []
superseded_by: ""
decision: ""
weight: 1
lastmod: 2026-12-10
---

This page proposes the process by which a request for a new capability is shaped before anyone builds it, and it is written as the first proposal that follows that process. Nothing in it has been accepted.

## Decision brief

**Problem:** An idea can become a substantial build before anyone has set out its alternatives, its owner or its cost, and the platform has no single place that says how an idea is taken in, shaped and decided.

**Recommendation:** Adopt a numbered proposal, called a BEP, kept in Machine's `design-docs/proposals/`, that adds only a stage, a fixed shape for the owner's decision brief and five rules to what already exists. Shaping defaults to one agent that drafts and one independent agent that criticises, capped at US$1.40 in model cost.

| Option | Consequence |
|---|---|
| Adopt this proposal | One home and one number for each proposal, with no new tool and no new service. |
| Adopt the origin's fourteen sections and seven perspectives | Most of the US$5 experiment cap is spent on every proposal before any evidence is gathered. |
| Leave things as they are | Interlock keeps unnumbered notes, Circuit's notes stay on a branch, and agents can still propose what is already built, as happened twice on 9 December 2026. |

**Evidence:** The two existing `proposals/` folders, the decision records and the charter were read. The cost of shaping is estimated from list prices and has not been measured.

**Decision required:** Whether Machine is the one home for BEPs, and whether the stage and authority table is the rule agents follow.

**Not proposed:** A tracker, a dashboard, a bot that advances proposals, or any change to the charter's tiers.

## Origin

The owner asked on 9 December 2026 for a standard way for the agents that build Backbar to take in, scope, document and discuss feature requests and proposals. The request is kept word for word in the [appendix](#appendix-the-origin-as-the-owner-wrote-it). The owner also asked for the observation pipeline in the same message, and [BEP 0002](0002-engineering-observations.md) takes that part. The request asks for the idea to be scoped and considered, so no agent should treat this proposal as adopted until the owner decides.

## What changes and what does not

Nothing that exists is replaced. The charter's preference order, its three decision tiers and its six questions for a substantial change stay as they are, and a BEP answers the six questions. The placement record's three questions decide which component owns a change. A decision record states the outcome once a BEP is accepted. Build journals are cited as evidence, the four defect-classification fields in [closed-loop experiments](../decisions/closed-loop-experiments.md) are used when a BEP responds to a defect, and the [experiment spend cap](../decisions/experiment-spend-cap.md) bounds any experiment. A GitHub issue is opened only for an accepted BEP, and a third-tier BEP's pull request carries the charter's `hold` label until the owner decides.

What is new is a number, a stage, the shape of the decision brief and the rules below.

## One home and numbering

BEPs live in `design-docs/proposals/` in Machine, because Machine already holds the decision records, the charter and the placement record that every BEP refers to. Each page is named `NNNN-short-name.md`, the four-digit number is never reused, and an author takes the next number after the highest one on `main` and in any open pull request. The later of two pull requests that take the same number renumbers itself.

A proposal needs a BEP when it changes a shared interface, the security model, the deployment mechanism, what an application can do, or the engineering environment. A typo, a reproducible defect and a first-tier change need none. A proposal that concerns one component only stays in that component's `design-docs/proposals/` folder as an unnumbered design note, and it moves to Machine with a number if it affects a second component. Nothing already written is moved or renumbered.

The front matter of a BEP holds `title`, `number`, `status`, `date`, `contact`, `decided-by`, `supersedes`, `superseded_by` and `decision`. The `status` is a stage or a disposition from the table below, and `decision` names the decision record once there is one.

## The register

The [feature register](../register.md) is the index of every feature's state, which is built, in progress, accepted, proposed, an idea or declined. It lands with the `docs/feature-register` pull request, and until then the link does not resolve. A BEP is the detailed record behind one entry. Each BEP has an entry, made when it is captured, and the entry's state changes in the same pull request that changes the BEP's stage. Captured and Deferred read as an idea, Shaping to Proposed read as proposed, Accepted reads as accepted, Implementing reads as in progress, Verified reads as built, and Rejected reads as declined with the reason and a link to the decision record.

Before any proposal is opened, the agent searches the register and the decision records, and the BEP's origin section says what each search found. A feature shown as built, in progress or accepted is not proposed again, and the agent tells the person who asked where it stands. A declined feature is proposed again only with evidence that the reason has changed.

## Stages and authority

An exploratory remark never grants authority to change anything in production. Permission to prototype is not permission to merge, deploy or enlarge the architecture, and the table says what an agent may not do at each stage. The right-hand column uses the charter's tiers.

| Stage | Agents may | Agents may not | Who moves it on |
|---|---|---|---|
| Captured | Read existing documentation and implementations, and search the register, the decision records and the BEPs. | Change anything. | The agent that captured it, once the origin is recorded and the search is done. |
| Shaping | Research alternatives, inspect code and design an experiment. | Build anything that runs. | The shaping agent, when the BEP is complete. |
| Experimental | Build an isolated prototype within the spend cap, on a drill box or locally. | Merge, deploy, touch an instance, or spend beyond the cap. | The shaping agent, when the experiment has finished or stopped for cost. |
| Proposed | Submit the recommendation and the decision brief. | Start implementing. | An independent agent reviews a second-tier change and applies the `reviewed` label, and the owner decides a third-tier change. |
| Accepted | Open the implementing issues, each naming the BEP. | Widen the scope. | The agent that opened the issues, when the work starts. |
| Implementing | Make routine engineering decisions within the scope. | Change the scope, which returns the BEP to Proposed. | The agent, when the acceptance criteria are met. |
| Verified | Record the acceptance evidence against the origin's objective. | Close a BEP whose criteria were not tested. | A different agent from the builder, for a second-tier or third-tier change. |

A BEP can also end as Rejected, Deferred or Superseded, and it is kept with its reason. Production changes, spending above the cap, new accounts, the deletion of real data and wording that end users read remain the owner's decision every time.

## How the owner receives a decision

The owner reads the decision brief at the top of the BEP, which has the shape of the one above. It states the problem in one sentence, the recommendation in one sentence that names the owning component, the alternatives in a table including leaving things as they are, the evidence with each piece marked measured, inferred or unknown, the decision required, what is not proposed, and the cost of shaping and of building as a range. A third-tier BEP's pull request body is the brief, and the coordinating agent gives the owner the same brief and nothing longer. The shaping agent decides routine technical questions and lists each on one line under "Decided by the agent", so that the owner can overturn one.

## Shaping and its cost

The default is one shaping agent that drafts the BEP and one critic that has not seen the shaper's reasoning, and the pair is capped at US$1.40 in model cost, which includes the coordinating agent's own tokens. The critic is asked for the weakest part of the proposal and for what would change its mind, and any disagreement that remains stays in the BEP. A panel of further perspectives may be used by exception, with the owner's agreement and an estimate under the spend cap. Agreement between agents of one model family is weak evidence, and a BEP says so when that was its only review.

## Rules

1. Each underlying objective has one BEP, and a second proposal for the same objective is merged into it.
2. The agent searches the register and the decision records before it opens a BEP.
3. A BEP that adds something says what it deletes, or why nothing can be deleted.
4. Each investigation states its spend bound when it starts, which defaults to the cap.
5. The backlog is a list of possibilities and never of obligations, and only an accepted BEP with an authorised issue produces work.

## Consequences and open decisions

This proposal adds a folder and a front matter convention and removes no mechanism. It has no security consequence, because it grants no authority beyond the charter. It can be reversed by deleting the folder and the convention. After the first five BEPs the subtractive review asks whether the process earned its cost.

The owner decides whether Machine is the one home for BEPs, whether the stage and authority table is the rule, whether the default of one shaper and one critic is acceptable, and whether the register indexes every feature's state in the way described above.

## Disposition

Proposed. Nothing in it has been built, and no agent should apply it until the owner has decided.

## Appendix: the origin as the owner wrote it

The text below is the owner's message of 9 December 2026, unchanged except that the line that uses the word "Observatory", the glossary's retired name for Monitor, carries the check's marker. Its tables were pasted as tab-separated text, and they are kept in that form. <!-- retired-term-ok -->

```text
additionally, we should think about a related pipeline for feature requests/proposals to the agents building backbar. perhaps they should have a standardised way of taking these in, scoping, documenting, discussing etc?

Yes. I would develop these as two related pipelines feeding a common engineering decision process.

    Engineering observations are evidence from actual development experience.

    Proposals describe a desired capability, architectural improvement or change in direction.

Neither should automatically become an implementation task.

One of the dangers of developing Backbar at its current speed is that a casual suggestion can become a substantial implementation before its implications have been properly considered.

The agents need a standard way to distinguish exploring an idea from deciding to build it.
1. There are excellent established precedents

I would combine several existing engineering practices rather than invent another project management methodology.

Existing practice
    

What Backbar should adopt

Rust RFCs
    

Motivation, alternatives, drawbacks and discussion before substantial changes

Python PEPs
    

Numbered proposals, explicit decisions, permanent history

Kubernetes Enhancement Proposals
    

Production readiness, acceptance criteria and staged implementation

Basecamp Shape Up
    

Bounded scope, appetite, non-goals and early investigation of complexity

Architecture Decision Records
    

Concise records of decisions, rationale and consequences

Rust's RFC process explicitly encourages preliminary discussion and consideration of alternatives. Python maintains records of rejected and superseded proposals rather than simply deleting them. 
The Rust RFC Book+1

Basecamp's Shape Up methodology is particularly relevant to the way you work. It distinguishes shaping an idea from committing resources to implementing it, and identifies potentially expensive technical complications before development begins. 
Shape Up+1

I would borrow that distinction, but not its six-week development cycles. Backbar operates on a substantially shorter timescale.
2. A common engineering intake pipeline

Both pipelines should converge because observations frequently motivate proposals, while proposals often lead to investigations that generate new observations.

For example, your suggestion about headless applications could be strengthened by observations from agents repeatedly implementing unnecessary web frontends for scheduled tasks.

They are different kinds of evidence concerning the same potential improvement.
3. Backbar Enhancement Proposals

I'd consider a lightweight numbered proposal format — perhaps BEP, following Python's PEP and Kubernetes' KEP conventions.

Not every change requires one. Correcting a typo or repairing a reproducible defect should not involve architectural bureaucracy.

But changes to shared APIs, security models, deployment mechanisms, application capabilities or the engineering environment itself should normally have a proposal.

Section
    

Purpose

Origin
    

Original request, preserved without reinterpretation

Problem
    

What is actually missing or inadequate?

Desired outcome
    

What becomes possible or easier?

Current state
    

Relevant implementations and exact versions

Prior art
    

How do established systems address this?

Alternatives
    

Including doing nothing or removing functionality

Proposed direction
    

Preferred solution and rationale

Component ownership
    

Where the change belongs

Scope and non-goals
    

Explicit boundaries

Consequences
    

Security, complexity, resources and maintenance

Experiment
    

What evidence would establish value?

Acceptance criteria
    

Observable conditions for completion

Open decisions
    

Matters genuinely requiring judgement

Disposition
    

Accepted, rejected, deferred or superseded

This should be a living document during discussion, but the final accepted version should be preserved.
4. Preserve the original request

This is particularly important with agentic development.

Suppose you tell an agent:

    I wonder whether Backbar could learn from challenges encountered by people developing applications.

The agent should not silently transform that into:

    Implement a centralised telemetry service, ingestion API, analytics dashboard and automated issue creation pipeline.

Those are entirely different propositions.

The original statement should be retained, with subsequent interpretation clearly distinguished.

I would have agents identify the nature of incoming requests:

Request type
    

Appropriate response

Question
    

Investigate and explain

Idea
    

Capture and shape

Explicit research request
    

Research, compare and prototype if appropriate

Proposed architectural change
    

Prepare a BEP

Confirmed defect
    

Reproduce and repair within existing authority

Authorised implementation
    

Execute within the agreed scope

An exploratory suggestion should never implicitly grant authority to make production changes.
5. Standardise how agents discuss proposals

This is where I think Backbar could improve substantially on conventional RFC processes.

A discussion should not be a long sequence of agents agreeing with one another and adding increasingly elaborate suggestions.

Instead, require structured contributions from different perspectives.

Perspective
    

Question

Product
    

Does this solve a genuine user problem?

Architecture
    

Where does it belong?

Security
    

What new authority or trust boundary does it introduce?

Simplicity
    

Can we achieve the outcome by removing something?

Operations
    

What ongoing work does it introduce?

Evidence
    

What supports the proposed design?

Implementation
    

What is the smallest useful increment?

For substantial proposals, independent agents could examine these perspectives separately.

Their conclusions should be consolidated into the proposal, with genuine disagreements preserved.

Consensus between several agents is not proof that a design is correct.
6. Make decisions easy for the owner

You shouldn't have to review lengthy engineering discussions every time the agents encounter a decision.

The final output of proposal shaping should ideally resemble this.
Illustrative decision brief · BEP-014
Headless application services

Problem: Scheduled tasks and API services currently inherit unnecessary web application machinery.

Recommendation: Extend Gas with optional capabilities and reuse Circuit's existing execution primitives.

Alternatives considered

Option
    

Consequence

Extend Gas
    

Shared contracts and less duplication

Separate service template
    

Cleaner initial separation, more maintenance

Leave unchanged
    

Unnecessary frontend and deployment machinery

Evidence: A working prototype, independent acceptance tests and measured memory consumption.

Decision required: Whether to generalise Gas or introduce another template.

Not proposed: A new orchestration system, runtime service or separate application ecosystem.
Existing engineering decisions should not need to be revisited.

Ideally, this is all you need to read unless you want to investigate further.

The agent's job is to resolve routine technical questions, not simply package them up and present them to you.
7. Establish explicit authority to explore versus implement

I would distinguish the authority associated with each proposal stage.

Stage
    

Agents may

Captured
    

Investigate existing documentation and implementations

Shaping
    

Research alternatives, inspect code and design experiments

Experimental
    

Build isolated prototypes within approved resource limits

Proposed
    

Submit a recommendation and seek necessary decisions

Accepted
    

Implement the agreed design

Implementing
    

Make routine engineering decisions within scope

Verified
    

Record acceptance evidence and outcomes

Agents should not need your permission for every investigation or disposable experiment.

However, they should not interpret permission to prototype as permission to merge, deploy or expand the architecture.
8. Make proposal management itself subtractive

This must not become another source of context debt.

I would establish a few rules.

    One canonical proposal per underlying objective.

    Search existing proposals and architectural decisions before creating another.

    Merge overlapping proposals instead of pursuing competing implementations.

    Bound investigations by an explicit time or inference budget.

    Revisit accepted proposals when their assumptions become invalid.

    Record rejected ideas and why they were rejected.

    Never automatically convert the entire proposal backlog into agent tasks.

The last point matters considerably. A backlog should be a collection of possible opportunities, not a collection of obligations.
9. Connect proposals to existing Backbar mechanisms

You already have several pieces that should be reused.

Existing mechanism
    

Role in the proposal pipeline

Charter
    

Governs design evaluation

Architectural placement guide
    

Determines component ownership

Decision records
    

Preserve accepted engineering decisions

Build journals
    

Supply empirical evidence

Observation register
    

Supplies development experience

Prediction records
    

Define measurable expected improvements

Drillbox
    

Runs disposable experiments

GitHub issues
    

Track authorised implementation

Pull requests
    

Review implementation

Observatory  [retired-term-ok]
    

Presents relevant operational outcomes

I would distinguish a BEP from an architectural decision record.

A BEP describes something being considered.

An ADR records a decision that has actually been made.

An issue tracks work that has been authorised.

These serve different purposes and shouldn't be used interchangeably.
10. Example lifecycle using actual Backbar work

The headless services investigation is already quite close to this approach.

Stage
    

What happened

Origin
    

You asked whether scheduled services should be Gas applications

Research
    

Existing Circuit capabilities were examined

Alternatives
    

Generalised Gas versus separate templates

Experiment
    

Headless API and scheduler prototype

Evidence
    

Memory consumption, execution time and tests

Decision
    

Reuse Gas and promote reusable functionality to Circuit

Implementation
    

Scheduler and optional site declarations

Verification
    

Further clock-handling tests and integration changes

The missing pieces are a consistent proposal record, explicit disposition and verification against the original objective.

So we are formalising a process that already happens, rather than introducing an entirely new way of working.
```
