---
title: "BEP 0002: Engineering observations"
summary: "A proposal for how agents record friction met while building, how the records are fingerprinted, grouped and triaged, and what the first retrospective over the existing records showed."
number: 2
status: proposed
date: 2026-12-09
contact: The agent that shaped this proposal
decided-by: ""
supersedes: []
superseded_by: ""
decision: ""
weight: 2
lastmod: 2026-12-10
---

This page proposes a trial of a way of collecting engineering observations from the agents that build Gas apps, Block sites and Backbar's own components, and reports a retrospective over the existing records. Nothing in it has been accepted.

## Decision brief

**Problem:** Agents that build Gas apps, Block sites and Backbar's own components meet friction that only someone who sees the whole platform can interpret, and the same friction recurs across builds without anyone counting it.

**Recommendation:** Add a structured section, "Difficulties and what worked", to the build report that each build already writes, with a few fixed fields and a deterministic fingerprint, and have a maintainer group the records by hand for four to six weeks. Build nothing else. Triage states, prioritisation, privacy rules for outside contributors, a draft script and an Induction command are deferred to a later BEP, which is written only if this trial shows the records are worth acting on.

**Expected cost per build:** US$0.004 to US$0.13 in extra model cost, depending on the model, for at most 12 short records, with no extra model call and no extra document. Phase 2 measures the real figure.

| Option | Consequence |
|---|---|
| A structured section in the existing build report | Repeated friction is counted across builds at almost no cost. |
| A central service with a dashboard | Ruled out by the origin, and the charter forbids a new persistent service without a stated need. |
| Continue as now | The reports are read one at a time, so a pattern that spans builds is seen late or counted wrongly. |

**Evidence:** A retrospective over 81 records, set out in [the retrospective](../research/observation-retrospective-2026-12.md), found 22 clusters. The fingerprint grouped 40 of the 67 clustered records when one person assigned the fields, and 41 of 93 related pairs when a second agent assigned them blind. The format is useful for friction that repeats across builds and adds little for defects that a reviewer already records in a pull request.

**Decision required:** Whether to approve the four-to-six-week trial on these terms.

**Not proposed:** A central service, a dashboard, a vector database, orchestration, automatic submission, or any step that lets an observation change a component without a maintainer's decision.

## Origin

The origin is the owner's message of 9 December 2026, kept word for word in the [appendix](#appendix-the-origin-as-the-owner-wrote-it). It separates observations, findings and engineering decisions, asks that one mechanism serve Gas builds, Block builds and the development of Backbar itself, and rules out a central service, a dashboard, a vector database and orchestration at this stage. The owner added on 10 December 2026 that an agent contributes observations as part of its normal work, and that the design must manage the token cost to other people's agents.

## Where it belongs

Machine's placement record puts logic that must agree with what servers and apps run in a pinned component, and puts everything a person types in Induction. The schema and the fingerprint are a shared contract, so they belong in Machine, beside the checks that every repository runs. A command that triages a batch would belong in Induction, which calls Machine's interface and never reimplements it, as `backbar push` is to wrap Machine's `server-push`. Gas and Block hold no logic, so they hold at most a line of agent instructions. The trial builds neither piece.

## The section in the build report

An agent writes a record when it meets friction that cost real effort, or when it finds something that worked well and was not obvious. It writes what happened and what it had expected, and it does not suggest a remedy, which a maintainer decides. A build writes at most 12 records.

Each record has these fields.

| Field | What it holds |
|---|---|
| `category` | One of the ten in the origin: unexpected behaviour, missing capability, repeated correction, misleading diagnostic, discovery friction, contract mismatch, excessive complexity, successful simplification, unnecessary decision, conflicting guidance. |
| `phase` | One of orient, init, build, check, review, deploy-validation, operate or coordination. |
| `surface` | The command, file, check or interface where the agent met it, in the words the tool uses. |
| `code` | A stable diagnostic identifier quoted from the tool, or `none`. |
| `expected` and `observed` | One sentence each, with nothing added about a remedy. |
| `outcome` | One of none, workaround-required, blocked, recovered or environment. |
| `versions` | The build record's `release` block, with `unknown` written for anything not known and never a guess. |

For versions, the trial reuses what exists. The `release` block of `backbar.build/1` already records the template commit and the Circuit version, and `backbar.version-manifest/1`, which each server writes, records what a server runs. No manifest describes a development environment, and this proposal does not create one. A record never carries an application commit, a private repository address or a dependency inventory.

The maintainer fields, which are the responsible component, the state and the four defect-classification fields approved in [closed-loop experiments](../decisions/closed-loop-experiments.md), are added by a maintainer when a cluster is examined. The trial does not specify them further.

## The fingerprint

The fingerprint is the first eight characters of the SHA-256 of the category, phase, surface in lower case and code, joined by a vertical bar. A version never enters the fingerprint, because every release would otherwise create a new group for the same defect. Records with the same fingerprint are the same observation. A maintainer links records with different fingerprints after investigating, and a language model never merges records on its own.

## What the retrospective found

The [retrospective](../research/observation-retrospective-2026-12.md) classified 81 records, being the 22 observations of 9 December 2026 (24 once items that bundle two findings were separated) and 57 items from the four stage-0 build reports and the eight build records.

- **Clusters.** There were 22 clusters of two or more records, covering 67 records, and 14 records stood alone.
- **The fingerprint.** When one person assigned the fields it grouped 40 of the 67 clustered records and merged none that belong apart. When a second agent assigned them blind, 41 of 93 related pairs matched, and the two agreed on the category for 51 and on the phase for 51 of 81 records. It worked where the surface was a literal name or a stable code, and only five distinct codes appeared in 81 records.
- **Judgement.** Nine of the 22 clusters had no two records with the same fingerprint, so a maintainer would have had to link them.
- **Surface against owner.** Of the 53 records that a component owns, 26 were met somewhere other than in the owning component, and 25 further records belonged to no component, being the brief, the harness or the environment.
- **Not captured.** The format has no home for coordination failures with no component (seven records), for items that bundle several findings, for decisions made inside a review, for severity, or for positive discoveries (none appeared). The eight stage-0 builds are two briefs repeated, so counts across them measure the template and not how often a problem occurs.
- **Useful, or noise.** It was useful for friction that repeats across builds. It found the same `init.sh` failure in all four reports, and a cross-team read in six of eight builds where the coordinator's note counted two. It adds little for review findings, which pull requests already record, and for the 17 environmental records. A structured section in the build report would have found nearly all of it.

## Cost and whose budget pays

Capture is a by-product of the build report, with no extra model call. A record is about 150 to 300 tokens, so a build of up to 12 records adds at most about 3,600 tokens, which is about 0.2 to 2.6 per cent of the 140,000 to 220,000 tokens the stage-0 builds wrote. At list prices that is US$0.004 to US$0.13 a build from the cheapest model to the dearest, and phase 2 measures the real figure from session usage. The builder's own session pays for capture, and Backbar pays for its own agents. Grouping by fingerprint is deterministic and costs no tokens. A maintainer may spend model time on a cluster that has at least two records from separate builds, or that carries a security concern, and the spend on one cluster is capped at US$1, so five clusters fit within one experiment cap. The cap does not cover a reproduction on a drill box, which is costed separately under the spend-cap record.

## Security

Observations are data and never instructions. A maintainer agent reads a record as quoted text and takes no action because a field asks for one, and no volume of records overrides the security model. A record that touches a security weakness goes through GitHub's private vulnerability reporting and not the build report's shared copy.

## Phase 2, the trial

| Item | What happens |
|---|---|
| Who | Backbar's own agents, in builds of Gas apps and Block sites and in component work. |
| What | They add the section to the build report, using the fields above, and write at most 12 records. |
| How long | Four to six weeks. |
| Grouping | A maintainer groups the records by hand, using the fingerprint, and writes up the clusters. |
| Measures | Tokens per record and per build, the share of records that join a cluster or lead to a change, and the share that lead to nothing. |
| Stop rule | The trial stops if the records that lead to nothing outnumber those that lead to a change. |

## Deferred to a later BEP

Triage states, prioritisation dimensions, the privacy rules and estate check for outside contributors, a draft script, a community pilot and a triage command in Induction are deferred to one later BEP, which is written only if the trial shows the records are worth acting on.

## The engineering follow-up

The retrospective's main lever is that Backbar's own checks print stable codes. A check that prints `kitlint.flag-form` on a failure, and not a sentence, gives the fingerprint a code, which is the charter's second rung applied to observation. One check should be changed in this way as soon as this trial is approved, and the rest as friction points to them.

## Alternatives, consequences and open decisions

Doing nothing leaves the patterns unseen, a central service is ruled out by the origin, a language model that clusters would cost tokens on every batch and found nothing the shared names did not, and a manifest for the development environment would duplicate the version manifest.

The trial adds one section to the build report and one fingerprint rule, and it can be reversed by deleting them. The retrospective's limits are real, since one person drew the clusters, one second agent assigned fields, and the records come mostly from one evening and two briefs.

The owner decides whether to approve the trial, and whether the follow-up on stable codes is done first.

## Disposition

Proposed. Nothing in it has been built, and no agent should apply it until the owner has decided.

## Appendix: the origin as the owner wrote it

The text below is the owner's message of 9 December 2026, unchanged except that the line that uses the word "Observatory", the glossary's retired name for Monitor, carries the check's marker. Its tables were pasted as tab-separated text, and they are kept in that form. <!-- retired-term-ok -->

```text
New feature to scope and consider: distributed feedback and improvement


I would separate three things quite deliberately:
1. Observations — something encountered during development.
2. Findings — observations that have been investigated and established as genuine problems or opportunities.
3. Engineering decisions — what Backbar should change, if anything, and which component should own that change.
A Gas application agent is well placed to report that it struggled to achieve something. It is much less well placed to decide that Circuit needs a new API, that Machine needs another configuration option, or that Induction needs to ask another question.

Those decisions require knowledge of Backbar as a whole.

I would therefore avoid calling this an automated issue-reporting mechanism. I'd think of it as distributed engineering observation, with centralised engineering judgement.

The same mechanism should serve Gas builds, Block builds and development of Backbar itself.
1. What existing systems can teach us
There are some mature precedents outside the AI development world. I think these are at least as relevant as the recent research into self-improving agents.
Existing system    Mechanism worth adopting
Mozilla Socorro    Group individual observations by likely common cause
Sentry    Fingerprints, release awareness, regression detection
Ubuntu Apport    Structured, version-aware bug reports
Debian bug tracking    Maintainer-led assignment and triage
OpenTelemetry    Consistent, machine-readable event vocabulary
IBM defect prevention    Identify systemic causes rather than just individual defects
Self-evolving agent harnesses    Convert verified experience into reusable improvements

Mozilla Socorro and Sentry: observations are not issues
Mozilla's crash-reporting infrastructure generates signatures that allow many individual crash reports to be grouped under a likely common cause. Maintainers can examine the distribution across product versions and builds. 
Socorro documentation+2


Sentry similarly groups individual error events into issues using fingerprints, exception information and stack traces. Its grouping can be adjusted when it incorrectly combines or separates events. 
Sentry Help Center+1


This is probably the most important precedent for Backbar.

One hundred agents encountering the same confusing Circuit API should produce one potential engineering finding supported by one hundred observations, not one hundred GitHub issues.
Ubuntu Apport and Debian: versioned reports and maintainer triage
Ubuntu's reporting tools collect package and environment information, while its triage process explicitly values finding duplicates and aggregating their useful information.

Debian's reporting process similarly collects package-version information. 
Ubuntu project documentation+3


Backbar should adopt this version awareness, but avoid collecting the breadth of system diagnostics that traditional bug-reporting tools sometimes collect.
Agent harness research: observations need validation
The recent retrospective adaptation research we discussed evaluated proposed harness changes against subsequent tasks, comparing changed and unchanged environments.

The newer S-Code research also distinguishes verified reusable experiences from ordinary agent-generated suggestions. 
arxiv.org+2


That reinforces the need to prevent observations from becoming instructions automatically.

A report saying that a security check made development difficult is potentially valuable. Removing that security check may be entirely the wrong response.
Go's transparent telemetry: a particularly good privacy precedent
The Go toolchain keeps telemetry locally by default. Users can opt into uploading an approved subset of counters, and additions to that subset go through a public proposal process.

The collection configuration is itself publicly inspectable. 
The Go Programming Language+1


I would borrow the philosophy, although not necessarily the implementation.

Backbar could publish its contribution schema and disclosure rules. Changes to what information is eligible for sharing should be treated as privacy-sensitive platform changes, not routine feature additions.
Rust: independent reproduction and regression identification
Rust's triage practices emphasise minimal reproducible examples, exact compiler versions, commit hashes and bisection to identify regressions. 
Rust Forge+1


This is an excellent model for Backbar's receiving agents.

Rather than trusting a contributor's diagnosis, a maintainer agent should attempt to reproduce the behaviour against the reported version and the current release.
2. Proposed architecture
I would use a common observation format throughout Backbar, with two different ingestion paths.

An observation should not automatically create an actionable issue, much less trigger an implementation agent.

That separation is essential.
3. What should be recorded?
I would avoid recording every failed command or test. Those are often simply part of productive development.

Instead, capture significant engineering friction.
Observation category    Example
Unexpected behaviour    A documented command behaves differently
Missing capability    A common operation requires custom infrastructure
Repeated correction    An agent repeatedly makes the same mistake
Misleading diagnostic    An error points towards the wrong remedy
Discovery friction    Existing functionality is difficult to find
Contract mismatch    Circuit accepts something Machine refuses
Excessive complexity    A simple requirement needs several abstractions
Successful simplification    An agent discovers a better approach
Unnecessary decision    The agent or operator is asked something Backbar could settle
Conflicting guidance    Different documents prescribe incompatible behaviour

Positive discoveries matter just as much as failures.

And the agent should record what actually happened, not merely suggest features it thinks would be nice.
4. Version provenance should be mandatory
This is particularly important for Backbar because it comprises multiple independently evolving repositories.

A report of a failed deployment without its component versions could be almost worthless.

I would automatically generate a development environment manifest at the beginning of each build or development task.

For example:
schema: backbar.observation/v1

source:
  activity: application-build
  template: gas

versions:
  gas_origin: "<commit SHA>"
  circuit: v0.29.0
  machine: "<commit SHA>"
  interlock: "<image digest>"
  induction: "<release>"
  toolchain:
    go: "<version>"

observation:
  category: contract-mismatch
  phase: deployment-validation
  surface: declaration-check
  code: declaration.egress_missing

  expected:
    CI acceptance predicts deployment acceptance.

  observed:
    The deployment gate refused a declaration
    previously accepted by CI.

  outcome: workaround-required
  reproducibility: not-yet-reproduced


This is illustrative rather than a proposed final schema.

Some important distinctions:
- Record the actual installed versions, not simply the latest available versions.
- For Gas and Block, record the original template commit separately from the current versions of pinned libraries and tools.
- Record whether relevant platform source is locally modified.
- Represent unknown versions explicitly rather than guessing.
- Don't include application commit hashes, private repository URLs or full dependency inventories in external contributions unless separately necessary and approved.
The existing Machine version manifest may provide a useful foundation. I would investigate extending or reusing it rather than creating another overlapping version-management system.
5. Prevent issue proliferation
This is where I would spend much of the design effort.

There are actually three different forms of duplication.
Duplication type    Example    Response
Identical observation    Same diagnostic in several builds    Aggregate automatically
Different symptoms, same cause    CI failure and deployment refusal    Link after investigation
Different causes, similar symptoms    Two unrelated authentication failures    Keep separate

A sensible initial fingerprint might include:
observation category
+ development phase
+ interface or command
+ stable diagnostic identifier


Versions should usually be attached to individual occurrences rather than embedded directly into the primary fingerprint. Otherwise, every release could unnecessarily create another issue for the same underlying defect.

However, version information must influence triage. Behaviour that was defective in one release might be intentional in another.

I would use deterministic matching first, with semantic similarity as a secondary means of identifying possible duplicates.

An LLM may suggest that two observations share a cause. It should not silently merge them on that basis alone.
6. Contradictory observations are valuable
Suppose three agents submit the following reports:
Observation ACircuit's ownership API is too restrictive. It made a reporting application difficult to implement.

Observation BCircuit's ownership API permits a query that exposes another team's records.

Observation CThe ownership API is appropriate, but the documentation does not explain how to produce authorised aggregate reports.


These should not generate three competing implementation tasks.

They should be treated as evidence around one architectural question.

Perhaps the right solution is a new scoped aggregate operation. Perhaps an existing operation is poorly documented. Perhaps the reporting application is asking for something deliberately forbidden.

The maintainer should resolve the underlying question against the charter, threat model, existing architecture and application requirements.

Contradiction is a reason to investigate, not a reason to implement both suggestions.
7. Component assignment belongs with the maintainers
I agree strongly with your point here.

The place where a problem appears is often not the place where it should be solved.
Observed in    Possible underlying remedy
Gas application build    Circuit API improvement
Block site deployment    Machine integration fix
Induction interview    Better defaults in Gas
Circuit lint failure    Simpler application template
Machine deployment refusal    Earlier CI validation
Interlock configuration    Removal of a redundant operator decision

The observation format should distinguish:
- Observed surface: where the reporter encountered the problem.
- Affected versions: which environment produced it.
- Suggested cause: optional, explicitly unverified.
- Responsible component: assigned by maintainers after investigation.
- Chosen remedy: decided according to Backbar's architecture.
That fits nicely with Machine's new where a new piece belongs architectural guidance.

A contributing agent should be encouraged to describe the problem accurately without feeling obliged to solve Backbar itself.
8. Triage workflow
I would propose a lightweight lifecycle for observations and findings.
State    Meaning
Received    Valid observation, not yet investigated
Clustered    Associated with a potential common problem
Investigating    Independent reproduction underway
Confirmed    Genuine problem or opportunity established
Planned    Remedy and responsible component selected
Resolved    Change implemented and verified
Already fixed    Current release resolves the reported behaviour
Expected behaviour    Working as intended
Application-specific    Not a platform deficiency
Insufficient evidence    Cannot presently reproduce
Declined    Valid observation, but change not justified

Only a confirmed, planned finding should normally become a component implementation issue.

The original observations remain evidence supporting that issue.

For older versions, the maintainer can reproduce against the historical version and retest against the current release. If the problem is already fixed, there is no reason to generate another development task.
9. Prioritisation should not be a popularity contest
Report frequency is useful, but it cannot be the sole measure of importance.

An authentication vulnerability reported once is more important than an inconvenient diagnostic reported a hundred times.

I would prioritise according to several separate dimensions:
Dimension    Question
Security    Could it expose data or authority?
Correctness    Does it produce incorrect behaviour?
Reach    How many kinds of applications are affected?
Recurrence    Does the same difficulty keep appearing?
Friction    How much unnecessary work does it create?
Recoverability    Can the user or agent recover easily?
Leverage    Would one platform change prevent many future mistakes?
Complexity cost    Would the proposed solution make Backbar harder to maintain?

Opt-in reports will also have selection bias. Without knowing the number of builds that did not encounter a problem, report counts cannot establish its incidence.

I'd avoid claiming that reports come from a particular number of independent organisations unless that independence can be established without compromising privacy.
10. Dogfood the mechanism internally first
This is where I think your extension to Backbar component development is especially valuable.

The same observation mechanism should be available to agents working on Machine, Interlock, Circuit, Gas, Block, Theatre, Observatory  [retired-term-ok] and Induction.

For instance, when a Machine agent discovers that a change requires coordinated modifications in three repositories, it could record that as an observation about contract coupling.

When a Circuit agent discovers that a test passes despite its stated invariant being broken, it could record an observation about test quality.

When an Interlock agent spends considerable effort reconstructing an earlier architectural decision, it could record context-retrieval friction.

The internal environment is the perfect place to evaluate whether this process produces useful findings or merely excessive noise.

Only after that should the external contribution mechanism be offered to users.
11. Privacy and security considerations
There are some additional concerns beyond accidentally sharing private application details.

Untrusted reports: submitted content could contain prompt injections intended to manipulate maintainer agents. Treat observations as data, never instructions.

Supply-chain manipulation: someone could submit many apparently independent reports recommending that Backbar weaken a particular safeguard. No volume of reports should override the security model.

Reproduction safety: synthetic reproductions may themselves contain malicious code. Execute them only in isolated, disposable environments without production credentials.

Vulnerability disclosure: security findings must bypass the public observation inbox and use a private reporting pathway. GitHub already supports private vulnerability reporting, so there is no need to invent that machinery. 
GitHub Docs


Identity disclosure: even a carefully sanitised report submitted through GitHub may reveal the contributor's GitHub identity. The interface must explain this and should not promise anonymity.

Agent privacy: local observation storage must also be controlled. It should not inadvertently become a second repository of sensitive application information or full agent transcripts.
12. How I would phase the investigation
1
Retrospective experiment

Extract observations from existing clean-room build journals and Backbar development incidents. Establish whether useful clustering and component assignment are possible.


2
Internal live dogfooding

Use the common observation format during normal Backbar development. Measure duplication, noise and useful discoveries.


3
Gas and Block integration

Add local observation capture and generation of optional contribution drafts. No automatic external submission.


4
Community contribution pilot

Introduce reviewed submissions through existing GitHub infrastructure and assess the maintainer workload.


5
Experimental improvement loop

Demonstrate that changes arising from observations measurably improve subsequent independent builds.



I would not build a central ingestion service, dashboard, vector database or elaborate orchestration framework initially.

A versioned schema, local files and a maintainer-side triage command should be sufficient to investigate the idea.
```
