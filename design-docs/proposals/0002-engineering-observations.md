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

This page proposes a way of collecting engineering observations from the agents that build Gas apps, Block sites and Backbar's own components, and of turning them into findings. It describes a design, reports a retrospective over the existing records, and builds nothing. Nothing in it has been accepted.

## Decision brief

**Problem:** Agents that build Gas apps, Block sites and Backbar's own components meet friction that only someone who sees the whole platform can interpret, and today that friction is lost in build reports, pull-request comments and the coordinator's memory. An agent that met it cannot tell whether Circuit needs a new interface, Machine a new option or Induction a new question, so the observation must reach a maintainer as evidence and never as an instruction.

**Recommendation:** Adopt a versioned observation record, written by the agent as part of the build report it already writes, with a deterministic fingerprint, a short list of triage states and a privacy check that reuses Machine's estate check. Build nothing beyond a schema and, later, a draft-and-check script in Machine and a triage command in Induction. Start with phase 2, an internal trial, and offer nothing to outside builders until the trial has measured the real cost.

**Expected cost per build:** US$0.004 to US$0.13 in extra model cost for capture, which is about 0.2 to 2.6 per cent of the tokens a build writes. The range runs from the cheapest model to the dearest, from 3 to 12 short records, and it assumes no extra model call. Turning records into a contribution draft costs nothing in model time. Maintainer-side triage costs Backbar, and not the builder, about US$1 for each cluster that passes the threshold.

| Option | Consequence |
|---|---|
| Structured records in the build report, a schema and a draft script | Repeated friction is counted across builds at almost no cost, and nothing is built that a maintainer has to run. |
| A central ingestion service with a dashboard | Rejected in the origin, and the charter forbids a new persistent service without a stated need. |
| Continue as now | The stage-0 reports already hold most of the friction, but they are read one at a time, so a pattern that spans builds is seen late or counted wrongly. |

**Evidence:** A retrospective over 81 records from the 22 observations of 9 December 2026 and the stage-0 build journals, set out in [the retrospective](../research/observation-retrospective-2026-12.md). It found 22 clusters. A fingerprint grouped 40 of the 67 clustered records correctly when one person assigned the fields, and 41 of 93 related pairs when a second agent assigned them blind. The format is useful for friction that repeats across builds and adds little for defects that a reviewer already records in a pull request.

**Decision required:** Whether to approve phase 2 on those terms, and whether a confirmed finding is a GitHub issue in Machine that uses the continuous review proposal's lifecycle.

**Not proposed:** A central service, a dashboard, a vector database, orchestration, automatic submission, or any step that lets an observation change a component without a maintainer's decision.

## Origin

The origin is the owner's message of 9 December 2026, kept word for word in the [appendix](#appendix-the-origin-as-the-owner-wrote-it) with one substitution, because it names the Monitor component "Observatory", the glossary's retired name, and this page writes "Monitor". The origin separates observations, findings and engineering decisions, asks that the same mechanism serve Gas builds, Block builds and the development of Backbar itself, and rules out a central service, a dashboard, a vector database and orchestration at this stage.

The owner added two requirements on 10 December 2026. First, an agent contributes observations as part of its normal work and not as a separate activity. Second, other people's agents will incur a token cost, so the design must manage that cost, and the section "Cost and whose budget pays" is the answer.

[BEP 0001](0001-enhancement-proposals.md) is the proposal process this page follows, and the two pipelines meet there, because an observation often motivates a BEP and a BEP often leads to new observations.

## Where it belongs

Machine's placement record asks where a new piece belongs by three questions in order. The first asks whether the piece must agree with what a server or an app actually runs, in which case it belongs in Machine, Circuit or Interlock, whichever owns that job. The second asks whether a person types it, in which case it belongs in Induction as a call to the owning component. The third asks whether it is a choice about one server, or only a starting shape.

The answers for this proposal are as follows.

| Piece | Component | Reason |
|---|---|---|
| The observation schema, the controlled lists, and the fingerprint function | Machine | They are a contract that Circuit, Interlock, Gas and Block must agree on, and Machine already holds the checks and operator scripts that every repository runs. |
| The privacy check (`scripts/check-estate-terms.py`) | Machine | It already exists there. The pull request that adds it, number 451, is open, and the other repositories copy the script unchanged. |
| The script that validates a record and produces a contribution draft | Machine | It applies the schema and the privacy check, and nothing in it is typed by a person. |
| A command that triages a batch, such as `backbar observe triage` | Induction | The placement record puts everything a person types in Induction, which calls the interface of the pinned component and never reimplements its logic. Machine's `server-push` helper, which `backbar push` is to wrap, is the precedent. |
| A record's text, in the working repository | The repository where the work happens | It is a local file, and it is never committed to a shared repository without review. |
| Reading the clusters over time | Monitor | Monitor reads and shows evidence and never decides, so it may present counts, and it must not act on them. This is later work and is not proposed here. |

Gas and Block hold no logic, and a template that copied the check would let each copy drift, so Gas and Block hold at most a line in their agent instructions and a place to put records.

## Observations, findings and decisions

The origin separates three things, and this proposal gives each a place.

| Thing | What it is | Where it lives |
|---|---|---|
| An observation | Something an agent met while working, recorded as it happened and not interpreted. | A short record, written inside the build report or the pull-request note, and kept locally. |
| A finding | One or more observations that a maintainer has investigated and established as a genuine problem or opportunity. | A GitHub issue in Machine, labelled `finding`, which links the fingerprints and the build records as its evidence. |
| An engineering decision | What Backbar should change, if anything, and which component owns the change. | A BEP when the change is second-tier or third-tier, and otherwise the component's own issue and pull request. |

The continuous review proposal already describes one register, kept as GitHub issues with a lifecycle that runs from Suspected, through Reproduced and Accepted, to Fixed and Verified. That proposal has not been built, and no issue form exists in any repository. This proposal reuses it and adds none, and it asks the owner in the open decisions to confirm that a finding is an issue in that register.

## What an observation holds

An agent writes a record when it meets friction that cost real effort, and not for every failed command. It writes what happened and what it had expected, and it does not suggest a remedy, which the maintainers decide. The categories are the ten that the origin lists, which are unexpected behaviour, missing capability, repeated correction, misleading diagnostic, discovery friction, contract mismatch, excessive complexity, successful simplification, unnecessary decision and conflicting guidance. A positive discovery is as welcome as a failure.

```yaml
schema: backbar.observation/1
source:
  activity: application-build        # application-build, site-build, component-work
  template: gas                      # gas, block, or none
versions:
  from: build-release                # build-release, version-manifest or manual
  template_commit: "4990cea"         # the origin commit of the template
  circuit: v0.28.0
  machine: unknown                   # unknown is written, never guessed
  interlock: unknown
  induction: unknown
  platform_modified_locally: unknown # yes, no or unknown
observation:
  category: contract-mismatch
  phase: check                       # orient, init, build, check, review, deploy-validation, operate, coordination
  surface: kitlint                   # the command, file, check or interface where it was met
  code: none                         # a stable diagnostic identifier, or none
  expected: A check that CI runs also predicts the deployment's acceptance.
  observed: The deployment gate refused a declaration that CI had accepted.
  outcome: workaround-required       # none, workaround-required, blocked, recovered, environment
  reproducibility: not-yet-reproduced
  security_relevant: false           # true stops the draft, see "Security"
  suggested_cause: ""                # optional, and explicitly unverified
maintainer:                          # filled in by a maintainer, never by the contributor
  responsible_component: ""
  state: received
  odc:
    introduced: ""                   # where the defect was introduced
    detected_by: ""                  # what detected it
    escaped_because: ""              # why it escaped earlier detection
    prevention_rung: ""              # the charter's rung, 1 to 6
```

The four fields under `odc` are the four that the owner approved for the review form in [closed-loop experiments](../decisions/closed-loop-experiments.md). They belong to the maintainer, because the answers to them are post-mortem questions that the person who met the problem usually cannot answer. The contributor may leave them out, and a record is valid without them.

### Versions

The owner asked that the existing Machine version manifest be reused before anything is invented, and the investigation found two sources, and a gap.

- **`backbar.version-manifest/1`** is written by each server to `/var/lib/vps-deploy/version-manifest.json`, and `docs/12-applying-scaffold-updates.md` describes it. It records the server repository commit, the scaffold commit, the host's applied state, and every container's image digest, with a value that cannot be read written as `null`. It reports what the server runs, which is the property the origin asks for. It also holds the host name and the server repository's commits, so a record copies only the `machine` and `gateways` rows, and a draft never carries the other fields.
- **`backbar.build/1`**, the build record the journal already writes, holds a `release` block with the template commit and the Circuit version, and these are the exact fields the origin asks for under Gas and Block.
- **A development environment has no manifest.** Nothing records the installed Interlock digest, the Induction release or the toolchain for an agent's working tree. This proposal does not create one, because the origin warns against a second version-management system. Until phase 3, an agent copies the build record's `release` block, writes `unknown` for the rest, and says which source it used in `versions.from`.

The record never carries an application commit, a private repository address or a dependency inventory. A version never enters the fingerprint, and it is attached to each occurrence, and it influences triage, because a behaviour that was defective in one release may be intended in another.

## The fingerprint

The fingerprint is the first eight characters of the SHA-256 of four fields joined by a vertical bar, which are the category, the phase, the surface in lower case and the code. The code is the word `none` when the observation has no stable diagnostic identifier. The origin proposed the same four fields, and the retrospective tested them.

Deterministic matching decides what is the same observation. A language model may suggest that two observations share a cause, and a maintainer then links them after investigation. A model never merges two observations on that basis alone. There are three kinds of duplicate, and each has its response.

| Kind | Example from the retrospective | Response |
|---|---|---|
| The same observation in several builds | The `init.sh` pack fallback, in four builds | The fingerprint groups them automatically. |
| Different symptoms with one cause | A pilot app that did not finish its volunteer role, and three builds whose kit could not state "assigned records" | A maintainer links them after investigating. |
| Different causes with similar symptoms | Two environment failures that both stop `make lint` | They stay separate, because their surfaces differ. |

The retrospective found that the fingerprint's weak point is its two free-text fields. Only five distinct codes appeared in 81 records, so the fingerprint relied almost wholly on the surface, and two agents wrote the same surface in different words. The lever is therefore Backbar's own diagnostics. A check that prints a stable identifier on a failure, such as `kitlint.flag-form` in place of a sentence, gives the fingerprint a code, and that is the charter's second rung applied to observation. Where a check has no identifier, the surface is chosen from a short list kept beside the schema, and this proposal asks that the list be seeded from the surface column of the retrospective.

## Triage states

The states are those of the origin. Seven are stages of a life, and five are the ways it can end without a change.

| State | Meaning |
|---|---|
| Received | A valid observation that nobody has investigated. |
| Clustered | The observation shares a fingerprint, or has been linked by a maintainer, with others. |
| Investigating | A maintainer is reproducing it against the reported version and the current release. |
| Confirmed | It has been established as a genuine problem or opportunity. |
| Planned | The remedy and the responsible component are chosen. |
| Resolved | The change has been made and verified. |
| Already fixed | The current release no longer shows the reported behaviour. |
| Expected behaviour | The platform works as intended. |
| Application-specific | It is not a deficiency of the platform. |
| Insufficient evidence | It cannot be reproduced at present. |
| Declined | It is valid, but a change is not justified. |

Only a Confirmed and Planned finding normally becomes an issue in a component's repository, and the observations remain attached to the issue as its evidence. An older observation is reproduced against its own version, then against the current release, and a behaviour that is already fixed produces no task.

The retrospective suggests two additions. "Environment" is a common outcome that is neither a defect nor an application matter, and the table above records it in the `outcome` field, and not as a state. "Responsible component" must allow three values that are not components, which are the brief, the harness that instructs the agents, and the environment, because 25 of the 81 records had one of them as their cause, and a further three had no owner yet.

## Prioritisation

Frequency is a signal, and never the whole of the priority. A maintainer records eight dimensions separately, and no composite score is computed, because a single number would hide the very difference the origin warns about, which is that one authentication defect outweighs a hundred inconvenient diagnostics.

| Dimension | Question |
|---|---|
| Security | Could it expose data or authority? |
| Correctness | Does it produce incorrect behaviour? |
| Reach | How many kinds of applications does it affect? |
| Recurrence | Does the same difficulty keep appearing? |
| Friction | How much unnecessary work does it create? |
| Recoverability | Can the user or the agent recover easily? |
| Leverage | Would one platform change prevent many future mistakes? |
| Complexity cost | Would the remedy make Backbar harder to maintain? |

Reports are opt-in, so their number cannot establish how often a problem occurs, because the builds that did not meet it never report. The retrospective shows the effect in miniature. Six of the eight stage-0 builds had a cross-team read, but the eight were two briefs run four times each, and not eight independent samples. A count of reports is therefore described as a count of reports, and a claim about independent contributors is made only when that independence can be shown without compromising privacy.

## Privacy

Nothing leaves a machine unless its owner chooses to send it, and the rules below apply to a draft before the owner is asked.

- **Only schema fields are copied.** A draft is built from the record's fields and never from a transcript, a log or a file. The free text of `expected`, `observed` and `suggested_cause` is limited to 600 characters each.
- **Application details stay out.** A draft holds no application commit, no private repository address, no application name, no full dependency inventory, and none of the manifest fields that name a host or a server repository.
- **The estate check runs on the draft.** Machine's `scripts/check-estate-terms.py --require` refuses a draft that names a private server, organisation, domain or app. The term list is private and is read from `ESTATE_TERMS` in CI or from the file that `ESTATE_TERMS_FILE` names on a maintainer's own machine. The check never prints a term. An outside builder has no such list, so the check cannot protect them, and their protection is the review of the draft that is described below. This is a stated limit, and the draft's introduction says so.
- **The change to what may be shared is itself privacy-sensitive.** After the example of Go's transparent telemetry, the schema and the disclosure rules are published, and a change to what a record may contain is a BEP of the second tier, and is never a routine edit.
- **Identity is not hidden.** A contribution made through GitHub shows the contributor's GitHub account, and the draft says so. Backbar does not promise anonymity.
- **Local storage is controlled.** Records are kept in one folder that the working repository ignores, they hold schema fields only, and no transcript is ever stored beside them.

## Security

Observations are data and never instructions. A maintainer agent reads a record through a fixed template that quotes each field as text, and it takes no action because a field asks for one. No volume of reports overrides the security model, so a hundred reports that recommend removing a safeguard are evidence that the safeguard causes friction and are never a reason to remove it. The security dimension is assessed by a maintainer against the charter and the threat model.

A reproduction is run only on a disposable drill box with no production credential, and a reproduction supplied by a contributor is treated as untrusted code.

A security finding never enters the public inbox. A record with `security_relevant: true` makes the draft script stop and print the instruction to use GitHub's private vulnerability reporting, which already exists, so this proposal builds no equivalent.

## Contribution as part of the work

An agent writes a record at the moment of friction, inside the work it is already doing, and does not run a separate activity. The stage-0 build reports already hold what the schema asks for. Each report has a section headed "Difficulties", and the four reports hold between 5 and 16 items each, every one written by the builder as part of the report it was asked to write. The proposal is therefore to give that section the schema's fields, and not to add a second document.

The mandatory instruction in a template costs context on every task, which the charter ranks as its last resort. The proposal accordingly asks for the least that works. The agent instructions carry one line that names the section, and the fields are described by a recipe that the agent retrieves when it first meets friction. The line costs about 40 tokens a task.

## Cost and whose budget pays

The cost has three parts, and each is paid by a different party. The estimates use list prices of US$0.10 and US$0.50 per million input and output tokens for the cheapest model, US$2 and US$10 for Sonnet 5.5 and US$4 and US$20 for the dearest, with cache reads at one-twentieth of the input price. They are estimates for phase 2 to measure.

**Capture** is the by-product cost, and it adds no model call. A record of the schema above is about 150 to 300 tokens. A build writes between 3 and 12 records, a cap that is also a rule, so a build writes between about 450 and 3,600 tokens for them. The records stay in the session's context, so they are read again on each later turn from the cache, and the estimate allows for 75 such turns, which is fewer than most of the stage-0 builds' 134 to 256 and so errs towards a lower figure.

| Model | Writing the records | Carrying them in context | Per build |
|---|---|---|---|
| Cheapest | US$0.0002 to US$0.002 | US$0.0002 to US$0.0014 | US$0.0004 to US$0.003 |
| Sonnet 5.5 | US$0.005 to US$0.036 | US$0.003 to US$0.027 | US$0.008 to US$0.063 |
| Dearest | US$0.009 to US$0.072 | US$0.007 to US$0.054 | US$0.016 to US$0.126 |

The stage-0 builds wrote between about 140,000 and 223,000 output tokens each, so 450 to 3,600 tokens is between 0.2 and 2.6 per cent of what a build writes, and the middle of the range, at 7 records of 200 tokens, is about 1 per cent. Counting the carrying cost, the overhead is estimated at a few per cent of a build's cost at most. The range for the brief is therefore **US$0.004 to US$0.13 a build**, from the cheapest model to the dearest.

**Turning records into a draft** costs no tokens. Validating the schema, computing the fingerprint and running the estate check are deterministic scripts. If an agent is asked to review the draft, it can read a plain rendering of the draft, which is a few hundred tokens, and the person reviewing it can do so without a model.

**The maintainer side** runs on Backbar's own budget. Grouping by fingerprint is deterministic and costs nothing. Model time is spent only on a cluster that passes a threshold, which is any record flagged as security-relevant, or at least three records from at least two separate builds, or two records that contradict each other. The reproduction of such a cluster has a default budget of US$1, so five clusters fit within one US$5 experiment cap.

| Step | Who pays | What they pay |
|---|---|---|
| Writing a record | The builder's own session | The 450 to 3,600 tokens above. For Backbar's own agents, Backbar pays. |
| Producing a draft | Nobody | A local script. |
| Reviewing a draft before anything leaves | The contributor | A minute of attention, and no model call is needed. |
| Sending a contribution | The contributor | Their GitHub account, and only when they choose. |
| Grouping and counting | Backbar | A deterministic script, at no model cost. |
| Reproducing and triaging a cluster | Backbar | Up to US$1 a cluster, and only for clusters over the threshold. |

For an outside builder, contribution is off by default and opt-in. The draft is produced after the build has finished, so it never slows the build and never blocks it, and a failure of the draft script is shown as a message and does not fail the build. Nothing is sent until the contributor has read the draft and agreed.

Phases 1 and 2 measure the real overhead before anything is offered outside. Phase 2 records the tokens written per record, the number of records per build and the carrying cost, taken from the session's own usage figures, and compares them with the estimates above.

## Phases

Only phase 2 is put to the owner for a decision. The later phases are described so that the first two are chosen with their purpose in view, and each would be a separate BEP.

| Phase | What happens | Exit measure |
|---|---|---|
| 1. Retrospective | Classify the existing observations and build journals into the schema. | Done in this pull request. |
| 2. Internal trial | Backbar's own agents write records in builds and in component work, as part of the build report or pull-request note, for a stated period. A maintainer groups them by hand and with a throwaway script, and nothing is built. | Measured tokens per record and per build, the share of records that join a cluster or lead to a change, and the share that lead to nothing, which is the noise. The trial stops if the noise exceeds the useful share. |
| 3. Gas and Block capture | Local capture, and the script that produces a draft and runs the checks. No automatic submission. | The draft passes the estate check on every record of phase 2 with no false pass found by a reviewer. |
| 4. Community pilot | Reviewed contributions through GitHub, with the maintainer workload measured. | The weekly maintainer cost is within the budget the owner sets. |
| 5. Improvement loop | A change that arose from observations is shown to improve later independent builds, by the closed-loop method. | A prediction record with a retained outcome. |

No central ingestion service, dashboard, vector database or orchestration is built in any phase.

## Result of phase 1

The [retrospective](../research/observation-retrospective-2026-12.md) classified 81 records, being the 22 observations of 9 December 2026 (24 once the items that bundle two findings are separated) and 57 items from the four stage-0 build reports and the eight build records. Its headline results are these.

- **Clusters.** There were 22 clusters of two or more records, covering 67 of the 81 records. Fourteen records stood alone.
- **What the fingerprint did.** When the person who drew the clusters also assigned the fields, the fingerprint grouped 40 of the 67 clustered records, and merged no records that belong apart. When a second agent assigned the fields blind, from the text alone, 41 of the 93 pairs of related records received the same fingerprint, and the agents agreed on the category for 51 and on the phase for 51 of 81 records. The pairs it grouped were the ones that carried a stable code or a literal command name.
- **What needed judgement.** Nine of the 22 clusters had no two records with the same fingerprint, and a maintainer would have had to link them. They included a rule that lived only in a memory note and was broken in three records, a coupling between a rename and a check in two components, and two defects in Interlock's mail handling.
- **Where the surface differed from the owner.** Of the 53 records that a component owns, 26 were met somewhere other than in the owning component. Twenty-two were met in a Gas build and belonged to Circuit (21) or Label (1), and the four from a demonstration instance's CI belonged to Machine. A further 25 records belonged to no component, being the brief (3), the harness (4) and the environment or the experiment's runner (18).
- **What the format failed to capture.** The format has no home for coordination failures that belong to no component, of which there were seven. It cannot hold an item that bundles several findings, as at least six of the 22 did. It has no way to hold a decision that was made inside a review. Sixty per cent of the records fell into one category, unexpected behaviour, which makes the category a weak discriminator. The reports contained no positive discovery at all.
- **Useful, or noise.** The format is useful for friction that repeats across builds. It exposed the `init.sh` failure in all four builds, a missing way to state "assigned to this volunteer" in two builds and three records, a conflict between a recipe and a test in two, and a cross-team read that the scoring recorded in six of the eight builds, against the two that the coordinator's note counted for the Requests brief. It adds little for defects that a reviewer finds in a pull request, because the pull request already records them, and 17 of the 81 records were environmental and needed no platform change. A fair summary is that the structure earns its keep on the stage-0 kind of record and is close to noise on the others, so phase 2 should begin with builds and leave review findings to the existing defect fields.

## Alternatives considered

- **Do nothing.** The build reports already hold much of this, but they are read one at a time, which is how the six-build pattern was seen as two.
- **A central service.** The origin rules it out, and the retrospective gives no reason to reverse that.
- **A language model to cluster.** A model may suggest links, but the retrospective's useful clusters were found by shared names and surfaces, which are deterministic, and a model would cost tokens on every batch.
- **A new manifest for the development environment.** The origin warns against a second version system, and phase 3 can read versions from files that already exist.

## Consequences

The permanent obligations are one schema, one list of surfaces and one check. The security consequence is that the system reads text from strangers, which is the reason for the rules that make it data, and for phase 4's separate review. The complexity cost is low because every part of phases 1 to 3 is a file or a script, and the ledger's counts of services and dependencies do not move.

The proposal can be verified by phase 2's measures, and it can be reversed by deleting the schema and the one instruction line, because nothing depends on a record.

The retrospective's limits are real. One person drew the clusters, and one second agent assigned fields, so the figures are indicative. The stage-0 builds are two briefs repeated and not independent samples. Most of the 22 observations came from one coordinator's evening.

## Open decisions

1. Whether to approve phase 2, as a trial that starts with builds and measures its own token cost.
2. Whether a finding is a GitHub issue in Machine, using the continuous review proposal's lifecycle, since no issue form exists yet.
3. The maintainer budget for model triage, which this page proposes as US$1 a cluster, with five clusters within one experiment cap.
4. Whether the retrospective's list of surfaces is seeded into the schema as the first controlled list.

## Disposition

Proposed. Nothing in it has been built, and no agent should apply it until the owner has decided.

## Appendix: the origin as the owner wrote it

The text below is the owner's message of 9 December 2026, unchanged except that the word "Observatory" appears once and is written "Monitor", which the glossary gives as its current name. Its tables were pasted as tab-separated text, and they are kept in that form.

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

The same observation mechanism should be available to agents working on Machine, Interlock, Circuit, Gas, Block, Theatre, Monitor and Induction.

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
