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

This page proposes the process by which a request for a new capability is shaped before anyone builds it, and it is written as the first proposal that follows that process. It describes a process and builds none of it. Nothing in it has been accepted.

## Decision brief

**Problem:** Backbar changes quickly, and an idea can become a substantial build before anyone has set out its alternatives, its owner or its cost. The platform has three partial answers, which are two unnumbered `proposals/` folders, the decision records and the charter, and none of them says how an idea is taken in, shaped, argued and either accepted or turned down.

**Recommendation:** Adopt a numbered proposal, called a BEP, kept in this folder, which reuses what exists and adds only a stage field, a fixed shape for the owner's decision brief and a short list of subtractive rules. Shaping defaults to one agent that drafts and one independent agent that criticises, at about US$0.70 to US$1.40 in total, and a panel of perspectives is used only for a second-tier or third-tier change.

| Option | Consequence |
|---|---|
| Adopt this proposal | One home and one number for each proposal, with no new tool and no new service. |
| Adopt the full process in the origin unchanged | Fourteen sections and seven separate perspectives for every proposal, which costs most of the US$5 experiment cap before any evidence is gathered. |
| Leave things as they are | Interlock keeps unnumbered notes, Circuit's notes stay on a branch, and a casual suggestion can still become an implementation. |

**Evidence:** The two existing `proposals/` folders, the decision records and the charter were read for this proposal, and the cost of shaping was estimated from Sonnet 5.5's list prices and from the measured cost of the stage-0 builds. No prototype was needed, because the proposal builds nothing.

**Decision required:** Whether Machine is the one home for BEPs, and whether the stage and authority table below is the rule agents follow.

**Not proposed:** A tracker, a dashboard, a bot that files or advances proposals, or any change to the charter's tiers.

## Origin

The owner asked on 9 December 2026 for a standard way for the agents that build Backbar to take in, scope, document and discuss feature requests and proposals. The request is kept word for word in the [appendix](#appendix-the-origin-as-the-owner-wrote-it), with one substitution, because the origin names the Monitor component "Observatory", which is the glossary's retired name, and this page writes "Monitor" in its place. The owner also asked for the observation pipeline in the same message, and [BEP 0002](0002-engineering-observations.md) takes that part.

The request does not say that a proposal process must be built. It asks that the idea be scoped and considered, so this page proposes a process, and no agent should treat it as adopted until the owner has decided.

## What exists and what changes

Most of what the origin asks for is already in the platform. The table says, for each existing mechanism, what this proposal leaves alone and what it changes.

| Mechanism | Where it is today | What changes |
|---|---|---|
| The charter's preference order and its six questions for a substantial architectural change | `docs/charter.md` | Nothing. A BEP's sections answer the six questions, and the order is applied when the BEP chooses a remedy. |
| The charter's three decision tiers | `docs/charter.md` | Nothing. The tier of a change decides who may move a BEP from one stage to the next. |
| The placement record | "Where a new piece belongs" in [How it fits together](../how-it-fits-together.md) | Nothing. A BEP's component ownership section answers its three questions in order. |
| Decision records | [`design-docs/decisions/`](../decisions/_index.md) | Nothing in the format. An accepted BEP produces one record, which states the decision and links the BEP. |
| Proposal folders | Interlock's `design-docs/proposals/`, and Circuit's, which exists only on the `file-per-team-design` branch | Existing pages are not renumbered or moved. They are component design notes, and a note becomes a BEP only when it meets the rule under "One home and numbering". |
| The feature register | `design-docs/register.md`, being written on the branch `docs/feature-register` | Nothing in its format. It becomes the index of every feature's state, as the section "The register" sets out. |
| Build journals | The build journal repository and each build's `BUILD-REPORT.md` | Nothing. A journal is cited as evidence, and a BEP never copies it. |
| The four defect-classification fields | Approved in [closed-loop experiments](../decisions/closed-loop-experiments.md), for the review form | Nothing. A BEP that responds to a defect carries the same four fields. |
| The prediction section | The pull-request template, never required | Nothing. A BEP's experiment section uses a prediction record when the BEP changes the agent harness. |
| The experiment spend cap | [Decision record](../decisions/experiment-spend-cap.md) | Nothing. The cap bounds an experiment under a BEP and the shaping of the BEP. |
| Drill boxes | [Decision record](../decisions/drill-boxes.md) | Nothing. Disposable experiments run there. |
| GitHub issues and pull requests | Each component's repository | Nothing. An issue is opened only for a BEP that has been accepted, and it names the BEP's number. |
| The `hold` label | Charter, third-tier procedure | Nothing. A third-tier BEP's pull request carries it until the owner decides. |

What is new is small. A BEP has a number and a stage. Its first screen is a decision brief of fixed shape. Its discussion has a stated default and a stated cost. The process carries the subtractive rules below.

## One home and numbering

BEPs live in `design-docs/proposals/` in Machine, because Machine already holds the decision records, the charter and the placement record that every BEP refers to, and because a proposal that touches two components belongs in neither of them. Each page is named `NNNN-short-name.md`, and the four-digit number is never reused. An author takes the next number after the highest one on `main` and in any open pull request. When two pull requests take the same number, the later one renumbers itself before merging.

A proposal needs a BEP when it changes a shared interface, the security model, the deployment mechanism, what an application is able to do, or the engineering environment itself. These are the second-tier and third-tier changes in the charter. A typo, a reproducible defect, or a first-tier change needs none.

A proposal that concerns one component only, such as Interlock's administration pages or Circuit's file-per-team design, stays in that component's `design-docs/proposals/` folder as a design note with no number. The note takes the front matter below so that it reads the same way, and it moves to Machine, with a number and a pointer left behind, if it turns out to affect a second component. Nothing already written is moved or renumbered by this proposal.

The front matter of a BEP holds these fields.

| Field | What it holds |
|---|---|
| `title` | "BEP NNNN: " followed by the subject. |
| `number` | The four-digit number, written without the leading zeros. |
| `status` | One of the stages and dispositions in the table below. |
| `date` | The day the BEP was captured. |
| `contact` | The person or agent who owns the draft. |
| `decided-by` | Who made the decision, once there is one. |
| `supersedes` and `superseded_by` | The BEPs this one replaces or that replaced it, named by file name without `.md`. |
| `decision` | The decision record that states the outcome, once the BEP is accepted, rejected or deferred. |

The same field names are used by decision records, so the existing check's habit of resolving names to files can be extended to BEPs later, and nothing in this proposal builds that check.

## The register

The [feature register](../register.md) is the index of every feature's state, which is built, in progress, accepted, proposed, an idea, or declined. This proposal does not duplicate it, and a BEP is the detailed record behind one entry in it. The register page is being written on the branch `docs/feature-register`, and this section assumes the page it describes.

Every BEP has an entry in the register, which is made when the BEP is captured and which links the BEP. The register's state follows the BEP's stage and is changed in the same pull request that changes the stage.

| BEP stage or disposition | The register entry's state |
|---|---|
| Captured | Idea |
| Shaping, Experimental or Proposed | Proposed |
| Accepted | Accepted |
| Implementing | In progress |
| Verified | Built |
| Rejected | Declined, with the reason and a link to the decision record |
| Deferred | Idea, with the reason it was deferred |
| Superseded | The entry points to the BEP that replaced it |

Before any new proposal is opened, the agent searches the register and the decision records, and the BEP's origin section says what each search found. A feature that the register shows as built, in progress or accepted is not proposed again, and the agent tells the person who asked where it stands. A feature shown as declined is proposed again only with evidence that the reason has changed. This rule exists because an agent proposed features that were already built twice on 9 December 2026.



An agent decides what kind of request it has received before it does anything, and records the kind next to the request.

| Kind of request | What the agent does |
|---|---|
| A question | Investigates and explains, and writes nothing down unless the answer should last. |
| An idea | Captures it as a BEP at the Captured stage, with the owner's words kept as written. |
| An explicit request for research | Researches, compares, and prototypes where that is within the cap. |
| A proposed architectural change | Prepares a BEP and shapes it. |
| A confirmed defect | Reproduces it and repairs it within the agent's existing authority, with no BEP. |
| An authorised implementation | Executes it within the agreed scope. |

An exploratory remark never grants authority to change anything in production. An idea such as "Backbar could learn from the difficulties of people building apps" is captured with that wording, and the agent's interpretation of it is written separately and labelled as interpretation.

## The sections of a BEP

The origin lists fourteen sections. Several answer questions that the charter and the placement record already ask, so this proposal keeps ten, and says where each of the others went.

| Section | What it holds | Where the origin's list went |
|---|---|---|
| Decision brief | The one-screen summary in the shape set out below. | New, and it is the part the owner reads. |
| Origin | The request, kept word for word, with any interpretation set apart. | Kept. |
| Problem and evidence | What is missing or inadequate, why it matters, and the evidence, including the desired outcome in one sentence. | The origin's Problem and Desired outcome are joined, and the charter's first two questions are answered here. |
| Current state | The relevant implementations, with exact versions where a version matters. | Kept. |
| Alternatives | Doing nothing, removing something, and each real option, with the prior art that supports each. | The origin's Prior art is folded in, so that a precedent is cited only where it bears on an option. |
| Proposed direction and owner | The preferred solution, the rung of the charter's preference order that it uses, and the component that owns it, by the placement record's three questions. | The origin's Proposed direction and Component ownership are joined. |
| Scope and non-goals | What the change covers and what it deliberately leaves out. | Kept. |
| Consequences | Security, complexity (the ledger's counts where they exist), resources, the permanent obligations, how the change will be verified, and how it can be reversed. | The charter's fifth and sixth questions are answered here. |
| Experiment and acceptance | The evidence that would establish value, the cost, and the observable conditions for completion. | The origin's Experiment and Acceptance criteria are joined. |
| Open decisions | Only what needs the owner's judgement. | Kept. |

The origin's Disposition is a front matter field, `status`, and not a section, so that it can be read without opening the page.

A BEP is a living page while it is under discussion. When it reaches a final status, its text is frozen in the way a decision record is, and a change in direction is a new BEP that supersedes it.

## Stages and authority

The origin sets out seven stages and what an agent may do at each. This table keeps them and adds what an agent may not do, because the origin's own warning is that permission to prototype is not permission to merge, deploy or enlarge the architecture. The right-hand column uses the charter's tiers, which decide who may move a BEP on.

| Stage | Agents may | Agents may not | Who moves it on |
|---|---|---|---|
| Captured | Read existing documentation and implementations, and search the register, the decision records and the BEPs. | Change anything. | The agent that captured it, once the origin is recorded, the search is done and the register entry exists. |
| Shaping | Research alternatives, inspect code, and design an experiment. | Build anything that runs. | The shaping agent, when the BEP has all ten sections. |
| Experimental | Build an isolated prototype within the spend cap, on a drill box or locally, and record the outcome. | Merge, deploy, touch an instance, or spend beyond the cap without the owner's agreement and an estimate. | The shaping agent, when the experiment has finished or has stopped for cost. |
| Proposed | Submit the recommendation, with the decision brief, for the decision its tier needs. | Start implementing. | A first-tier change needs no decision. An independent agent reviews a second-tier change and applies the `reviewed` label. The owner decides a third-tier change. |
| Accepted | Open the implementing issues in the owning component's repository, each naming the BEP. | Widen the scope. | The agent that opened the issues, when the work starts. |
| Implementing | Make routine engineering decisions within the scope. | Change the scope, which returns the BEP to Proposed as an amendment. | The agent, when the acceptance criteria are met. |
| Verified | Record the acceptance evidence and the outcome against the origin's objective. | Close a BEP whose criteria were not tested. | The verifying agent. A different agent from the builder, for a second-tier or third-tier change. |

A BEP can also end as Rejected, Deferred or Superseded. These are kept, with their reasons, and never deleted. A rejected idea is as useful to the next agent as an accepted one, because it stops the idea from being proposed again without new evidence.

Nothing in this table gives an agent authority that the charter and the owner's standing authorisations withhold. Production changes, spending above the cap, new accounts, the deletion of real data and wording that end users read remain the owner's decision every time.

## Discussion by perspective, and what it costs

The origin lists seven perspectives, which are product, architecture, security, simplicity, operations, evidence and implementation, and proposes that independent agents examine them separately for a substantial proposal. A fleet of seven agents is the costly end of that idea, and the owner capped an experiment at US$5, so the default is smaller.

**The default** is two agents. One shaping agent drafts the BEP and answers the seven questions itself. One critic, which has not seen the shaper's reasoning and receives only the draft, the charter and the placement record, then writes down where it disagrees. The critic's brief asks it to find the weakest part of the proposal and to say what would change its mind, and the shaper preserves any disagreement that remains in the BEP.

**A panel** of further perspectives is used only for a change that falls into the charter's second tier or higher. The shaper names the perspectives that bear on the change, usually security, architecture and simplicity, and gives the reason for each one it adds. Perspectives that do not bear on the change are not run.

The estimates below use list prices of US$2 per million input tokens and US$10 per million output tokens for Sonnet 5.5, with cache reads at US$0.10 per million. They are estimates and not measurements. The stage-0 builds of the closed-loop experiment, which cost about US$1.5 to US$1.9 each on a cheaper model, are the nearest measured figure, and each of those builds wrote about 140,000 to 220,000 output tokens, which is many times what any shaping agent writes. The first BEPs shaped under this process record their actual cost in their own Experiment section, and this table is then corrected.

| Arrangement | Assumption | Estimated cost |
|---|---|---|
| Shaping agent | About 100,000 tokens read, 30 turns carrying 60,000 tokens of context, and 15,000 tokens written. | US$0.50 to US$1.00 |
| One critic | About 40,000 tokens read, 10 turns carrying 40,000 tokens, 4,000 tokens written, and some code inspection. | US$0.15 to US$0.40 |
| Default total | The shaper and one critic. | **US$0.70 to US$1.40** |
| Panel of three perspectives | The shaper, with three critics in place of one. | US$0.95 to US$2.20 |
| Panel of seven perspectives | The shaper, with seven critics and a consolidation pass of about US$0.20 to US$0.40. | US$1.75 to US$4.20 |

Even the full panel stays under the cap, but it uses most of it, which leaves too little for the Experimental stage, and a panel never runs before the shaper has said which perspectives are needed. The agent that coordinates the shaping counts its own tokens in the estimate, as the spend-cap record requires. Consensus between agents of the same model family is not evidence that a design is correct, and a BEP says so in its Consequences section whenever its only review was by such agents.

## How the owner receives a decision

The owner reads one thing, which is the decision brief at the top of the BEP. It has a fixed shape, so that two briefs on different subjects can be read in the same way and in the same time.

- The brief states the problem in one sentence.
- The brief states the recommendation in one sentence that names the component that owns it.
- The brief sets out the alternatives in a table, each with its consequence, including leaving things as they are.
- The brief gives the evidence, and says whether each piece was measured, inferred or is unknown.
- The brief names the decision required, and lists only the matters that need the owner's judgement.
- The brief says what is not proposed, so that the owner can see the boundary.
- The brief gives the cost, as a range, of shaping the proposal and of building it.

A third-tier BEP's pull request carries it until the owner decides. |

What is new is small. A BEP has a number and a stage. Its first screen is a decision brief of fixed shape. Its discussion has a stated default and a stated cost. The process carries the subtractive rules below.

## One home and numbering

BEPs live in `design-docs/proposals/` in Machine, because Machine already holds the decision records, the charter and the placement record that every BEP refers to, and because a proposal that touches two components belongs in neither of them. Each page is named `NNNN-short-name.md`, and the four-digit number is never reused. An author takes the next number after the highest one on `main` and in any open pull request. When two pull requests take the same number, the later one renumbers itself before merging.

A proposal needs a BEP when it changes a shared interface, the security model, the deployment mechanism, what an application is able to do, or the engineering environment itself. These are the second-tier and third-tier changes in the charter. A typo, a reproducible defect, or a first-tier change needs none.

A proposal that concerns one component only, such as Interlock's administration pages or Circuit's file-per-team design, stays in that component's `design-docs/proposals/` folder as a design note with no number. The note takes the front matter below so that it reads the same way, and it moves to Machine, with a number and a pointer left behind, if it turns out to affect a second component. Nothing already written is moved or renumbered by this proposal.

The front matter of a BEP holds these fields.

| Field | What it holds |
|---|---|
| `title` | "BEP NNNN: " followed by the subject. |
| `number` | The four-digit number, written without the leading zeros. |
| `status` | One of the stages and dispositions in the table below. |
| `date` | The day the BEP was captured. |
| `contact` | The person or agent who owns the draft. |
| `decided-by` | Who made the decision, once there is one. |
| `supersedes` and `superseded_by` | The BEPs this one replaces or that replaced it, named by file name without `.md`. |
| `decision` | The decision record that states the outcome, once the BEP is accepted, rejected or deferred. |

The same field names are used by decision records, so the existing check's habit of resolving names to files can be extended to BEPs later, and nothing in this proposal builds that check.

## The kinds of request

An agent decides what kind of request it has received before it does anything, and records the kind next to the request.

| Kind of request | What the agent does |
|---|---|
| A question | Investigates and explains, and writes nothing down unless the answer should last. |
| An idea | Captures it as a BEP at the Captured stage, with the owner's words kept as written. |
| An explicit request for research | Researches, compares, and prototypes where that is within the cap. |
| A proposed architectural change | Prepares a BEP and shapes it. |
| A confirmed defect | Reproduces it and repairs it within the agent's existing authority, with no BEP. |
| An authorised implementation | Executes it within the agreed scope. |

An exploratory remark never grants authority to change anything in production. An idea such as "Backbar could learn from the difficulties of people building apps" is captured with that wording, and the agent's interpretation of it is written separately and labelled as interpretation.

## The sections of a BEP

The origin lists fourteen sections. Several answer questions that the charter and the placement record already ask, so this proposal keeps ten, and says where each of the others went.

| Section | What it holds | Where the origin's list went |
|---|---|---|
| Decision brief | The one-screen summary in the shape set out below. | New, and it is the part the owner reads. |
| Origin | The request, kept word for word, with any interpretation set apart. | Kept. |
| Problem and evidence | What is missing or inadequate, why it matters, and the evidence, including the desired outcome in one sentence. | The origin's Problem and Desired outcome are joined, and the charter's first two questions are answered here. |
| Current state | The relevant implementations, with exact versions where a version matters. | Kept. |
| Alternatives | Doing nothing, removing something, and each real option, with the prior art that supports each. | The origin's Prior art is folded in, so that a precedent is cited only where it bears on an option. |
| Proposed direction and owner | The preferred solution, the rung of the charter's preference order that it uses, and the component that owns it, by the placement record's three questions. | The origin's Proposed direction and Component ownership are joined. |
| Scope and non-goals | What the change covers and what it deliberately leaves out. | Kept. |
| Consequences | Security, complexity (the ledger's counts where they exist), resources, the permanent obligations, how the change will be verified, and how it can be reversed. | The charter's fifth and sixth questions are answered here. |
| Experiment and acceptance | The evidence that would establish value, the cost, and the observable conditions for completion. | The origin's Experiment and Acceptance criteria are joined. |
| Open decisions | Only what needs the owner's judgement. | Kept. |

The origin's Disposition is a front matter field, `status`, and not a section, so that it can be read without opening the page.

A BEP is a living page while it is under discussion. When it reaches a final status, its text is frozen in the way a decision record is, and a change in direction is a new BEP that supersedes it.

## Stages and authority

The origin sets out seven stages and what an agent may do at each. This table keeps them and adds what an agent may not do, because the origin's own warning is that permission to prototype is not permission to merge, deploy or enlarge the architecture. The right-hand column uses the charter's tiers, which decide who may move a BEP on.

| Stage | Agents may | Agents may not | Who moves it on |
|---|---|---|---|
| Captured | Read existing documentation and implementations, and search the decision records and BEPs. | Change anything. | The agent that captured it, once the origin is recorded and the search is done. |
| Shaping | Research alternatives, inspect code, and design an experiment. | Build anything that runs. | The shaping agent, when the BEP has all ten sections. |
| Experimental | Build an isolated prototype within the spend cap, on a drill box or locally, and record the outcome. | Merge, deploy, touch an instance, or spend beyond the cap without the owner's agreement and an estimate. | The shaping agent, when the experiment has finished or has stopped for cost. |
| Proposed | Submit the recommendation, with the decision brief, for the decision its tier needs. | Start implementing. | A first-tier change needs no decision. An independent agent reviews a second-tier change and applies the `reviewed` label. The owner decides a third-tier change. |
| Accepted | Open the implementing issues in the owning component's repository, each naming the BEP. | Widen the scope. | The agent that opened the issues, when the work starts. |
| Implementing | Make routine engineering decisions within the scope. | Change the scope, which returns the BEP to Proposed as an amendment. | The agent, when the acceptance criteria are met. |
| Verified | Record the acceptance evidence and the outcome against the origin's objective. | Close a BEP whose criteria were not tested. | The verifying agent. A different agent from the builder, for a second-tier or third-tier change. |

A BEP can also end as Rejected, Deferred or Superseded. These are kept, with their reasons, and never deleted. A rejected idea is as useful to the next agent as an accepted one, because it stops the idea from being proposed again without new evidence.

Nothing in this table gives an agent authority that the charter and the owner's standing authorisations withhold. Production changes, spending above the cap, new accounts, the deletion of real data and wording that end users read remain the owner's decision every time.

## Discussion by perspective, and what it costs

The origin lists seven perspectives, which are product, architecture, security, simplicity, operations, evidence and implementation, and proposes that independent agents examine them separately for a substantial proposal. A fleet of seven agents is the costly end of that idea, and the owner capped an experiment at US$5, so the default is smaller.

**The default** is two agents. One shaping agent drafts the BEP and answers the seven questions itself. One critic, which has not seen the shaper's reasoning and receives only the draft, the charter and the placement record, then writes down where it disagrees. The critic's brief asks it to find the weakest part of the proposal and to say what would change its mind, and the shaper preserves any disagreement that remains in the BEP.

**A panel** of further perspectives is used only for a change that falls into the charter's second tier or higher. The shaper names the perspectives that bear on the change, usually security, architecture and simplicity, and gives the reason for each one it adds. Perspectives that do not bear on the change are not run.

The estimates below use list prices of US$2 per million input tokens and US$10 per million output tokens for Sonnet 5.5, with cache reads at US$0.10 per million. They are estimates and not measurements. The stage-0 builds of the closed-loop experiment, which cost about US$1.5 to US$1.9 each on a cheaper model, are the nearest measured figure, and each of those builds wrote about 140,000 to 220,000 output tokens, which is many times what any shaping agent writes. The first BEPs shaped under this process record their actual cost in their own Experiment section, and this table is then corrected.

| Arrangement | Assumption | Estimated cost |
|---|---|---|
| Shaping agent | About 100,000 tokens read, 30 turns carrying 60,000 tokens of context, and 15,000 tokens written. | US$0.50 to US$1.00 |
| One critic | About 40,000 tokens read, 10 turns carrying 40,000 tokens, 4,000 tokens written, and some code inspection. | US$0.15 to US$0.40 |
| Default total | The shaper and one critic. | **US$0.70 to US$1.40** |
| Panel of three perspectives | The shaper, with three critics in place of one. | US$0.95 to US$2.20 |
| Panel of seven perspectives | The shaper, with seven critics and a consolidation pass of about US$0.20 to US$0.40. | US$1.75 to US$4.20 |

Even the full panel stays under the cap, but it uses most of it, which leaves too little for the Experimental stage, and a panel never runs before the shaper has said which perspectives are needed. The agent that coordinates the shaping counts its own tokens in the estimate, as the spend-cap record requires. Consensus between agents of the same model family is not evidence that a design is correct, and a BEP says so in its Consequences section whenever its only review was by such agents.

## How the owner receives a decision

The owner reads one thing, which is the decision brief at the top of the BEP. It has a fixed shape, so that two briefs on different subjects can be read in the same way and in the same time.

- The problem, in one sentence.
- The recommendation, in one sentence that names the component that owns it.
- A table of the alternatives, each with its consequence, including leaving things as they are.
- The evidence, stating whether each piece was measured, inferred or is unknown.
- The decision required, which names only the matters that need the owner's judgement.
- What is not proposed, so that the owner can see the boundary.
- The cost, as a range, of shaping the proposal and of building it.

A third-tier BEP's pull request is labelled `hold`, and its body is the decision brief, which is the charter's existing procedure. The agent that coordinates the work gives the owner the same brief in its reply, in no more words than the brief itself. Routine technical questions are not put to the owner. The shaping agent decides them and lists each one on a single line under "Decided by the agent" in the brief, so that the owner can overturn one without having to hunt for it. When the owner decides, the BEP records the decision, the date and the decider, and a decision record is written.

## Subtractive rules

A proposal process can become the largest source of context debt in the platform, so these rules apply to the process itself.

1. Each underlying objective has one canonical BEP. A second proposal for the same objective is merged into the first.
2. Before a BEP is captured, the agent searches the feature register first, and then the decision records, the BEPs, the build journals and the component proposal folders, and the BEP lists what the search covered.
3. Overlapping BEPs are merged and are never pursued as competing implementations.
4. Each investigation has a bound that is stated when it starts, either a spend, which defaults to the cap, or a number of days.
5. Each accepted BEP names the assumptions it rests on. When one of them stops being true, the BEP returns to Proposed and says why.
6. A BEP that proposes adding something says what it deletes, or says why nothing can be deleted.
7. Rejected and deferred BEPs are kept, with their reasons.
8. The backlog of BEPs is a list of possibilities and never a list of obligations. An agent never turns the list into tasks, and only an accepted BEP, with an issue the owner has authorised, produces work.
9. A BEP that has had no change for sixty days is marked Deferred by the next agent that finds it, and is not deleted.
10. After the first five BEPs, the platform's periodic subtractive review asks whether this process earned its cost, and it may recommend deleting the process.

## Alternatives considered

- **Leave things as they are.** The cost is the one in the problem statement, which is that suggestions can become implementations without alternatives, an owner or a cost.
- **Adopt the origin's section list and seven perspectives unchanged.** This duplicates questions the charter and the placement record already ask, and a full panel costs most of the cap for every proposal.
- **Use decision records alone.** A decision record states a decision that has been made, so it cannot hold an idea while it is being shaped, and the owner asked for that distinction.
- **Use GitHub issues alone.** An issue tracks authorised work. A backlog of issues is exactly the backlog of obligations that the subtractive rules forbid.
- **Build a proposal tool.** Nothing in this process needs one, and the charter prefers eliminating complexity to introducing mechanisms that manage it.

## Consequences

This proposal adds a folder and a front matter convention and removes no mechanism. Its permanent obligations are that an agent keeps a BEP's status current and that the subtractive review reads the folder. It has no security consequence, because it grants no authority beyond what the charter gives.

It can be verified by the first three BEPs that use it. Each of them should reach a decision with no more than the estimated shaping cost, and the owner should be able to decide each from its brief without opening anything else. It can be reversed by deleting the folder and the convention, because no component depends on either.

Its limits are that the cost figures are estimates, and that the critic is the same model family as the shaper, so that agreement between them is weak evidence.

## Open decisions

1. Whether Machine is the one home for BEPs, with component folders kept for notes about a single component.
2. Whether the stage and authority table above is the rule that agents follow.
3. Whether the default of one shaper and one critic is acceptable, and the panel is reserved for second-tier and higher changes.
4. Whether the register is the index of feature state, with an entry for every BEP that changes in the same pull request as its stage.
5. Whether to add "Observatory" to `scripts/retired-terms.json`, which does not list it today although the glossary retires it. The addition is one line of data, and this proposal does not make it.

## Disposition

Proposed. Nothing in it has been built, and no agent should apply it until the owner has decided.

## Appendix: the origin as the owner wrote it

The text below is the owner's message of 9 December 2026, unchanged except that the word "Observatory" appears once and is written "Monitor", which the glossary gives as its current name. Its tables were pasted as tab-separated text, and they are kept in that form.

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

Monitor
    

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
