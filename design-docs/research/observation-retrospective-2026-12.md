---
title: "Observation retrospective, December 2026"
summary: "A retrospective that classified 81 records from the observations of 9 December 2026 and the stage-0 build journals into the proposed observation schema, with the clusters, the fingerprint's agreement and the gaps in the format."
weight: 20
lastmod: 2026-12-10
---

This page is the evidence for phase 1 of [BEP 0002](../proposals/0002-engineering-observations.md). It builds nothing, and it changes no component.

## What was classified

The records come from three sources. The coordinator's list of 22 observations of 9 December 2026 was separated into 24 records where an item bundled two findings. The four stage-0 build reports that exist (`BUILD-REPORT.md`) gave 46 records, one for each item in their "Difficulties" sections and the shorter timeline of the fourth. The eight stage-0 build records gave 11 records, one for each invariant that the scoring suite found violated. Private names were replaced by generic ones before anything was recorded here.

Each record was given a category, a phase, a surface, a code, a responsible component and a triage state, using the schema in BEP 0002. Responsible component and state were assigned from what the source already said, and nothing was reproduced, so no record is above Clustered, apart from those whose source states that a fix was made. The clusters were then drawn by hand, as a maintainer would link them, and compared with what the deterministic fingerprint grouped. A second agent, given only the text of each record and the controlled lists, assigned the four fields again without seeing the first classification, and its fingerprints were compared in the same way. The second pass cost about US$0.15 in model time at list prices.

## Results

| Measure | Result |
|---|---|
| Records | 81 |
| Clusters of two or more records, drawn by hand | 22, covering 67 records, and 14 records stood alone |
| Fingerprint groups of two or more, when one person assigned the fields | 14, covering 40 of the 67 clustered records, with no record merged into a cluster it did not belong to |
| Related pairs given the same fingerprint, when a second agent assigned the fields blind | 41 of 93, with no group that mixed unrelated clusters |
| Agreement between the two classifiers | Category on 51 of 81, phase on 51 of 81, and code on 78 of 81 |
| Distinct codes in the records | 5, which are an error string and four invariant names |
| Clusters in which no two records had the same fingerprint | 9 of 22 |
| Records owned by a component but met elsewhere | 26 of 53 |
| Records that belonged to no component | 25, which are the brief (3), the harness (4), the environment and the experiment's runner (18) |
| Records in the single most common category, unexpected behaviour | 49 of 81 |
| Records in the category "successful simplification" | 0 |

The fingerprint's agreement came from the clusters whose members share a command name or a stable code. A cluster was recovered whole by one classifier's fingerprint when its surface was a literal name, as with `init.sh`, `mktemp` or `TestMigrationsKeepData`. It was not recovered when the cluster was a pattern that crossed surfaces, such as a rule that lived only in a memory note, or when the two classifiers wrote the surface in different words. Neither classifier merged records that a maintainer would keep apart.

## The clusters

The last two columns give the size of the largest fingerprint group inside the cluster, when one person assigned the fields and when a second agent did. A cluster of size equal to either figure was recovered whole by that fingerprint.

| Cluster | Records | Responsible | By one person | By the blind pass |
|---|---|---|---|---|
| A cross-team read, in a pilot app, in two scored builds of the Requests brief, in four of the Register brief, and in a design note that misdiagnosed the cause. | 8 | Circuit | 6 | 6 |
| Docker is not running or has hung. | 5 | environment | 3 | 3 |
| The `init.sh` pack fallback leaves the project broken and cannot be resumed. | 5 | Gas | 4 | 4 |
| The sandbox blocks listening on a local port, which stops the tests and tools that need one. | 5 | environment | 3 | 4 |
| Refusals by the permission classifier or the hand-back gate that an agent cannot resolve. | 4 | environment, unassigned | 1 | 1 |
| A rule or decision that lived only in a memory note and was missed. | 3 | Machine, harness | 1 | 1 |
| `make pack` runs with the wrong Go toolchain. | 3 | Gas | 3 | 2 |
| TLS to the Go module proxy fails in the sandbox. | 3 | environment | 3 | 3 |
| `doctor.sh` and `perf.sh` call `mktemp` unchecked. | 3 | Gas | 3 | 2 |
| The brief is out of step with the template or the kit. | 3 | brief | 2 | 1 |
| The kit has no way to say "assigned to this person". | 3 | Circuit | 3 | 3 |
| The scaffold bump pipeline in a demonstration instance. | 2 | Machine | 1 | 1 |
| A CI diagnostic that pointed to the wrong cause. | 2 | Machine | 1 | 1 |
| A change in one place that silently broke a coupled place. | 2 | Circuit, Machine | 1 | 1 |
| Interlock mail header and subject handling. | 2 | Interlock | 1 | 1 |
| A static check that missed a form of the thing it checks. | 2 | Circuit | 1 | 1 |
| An agent acted before it had read the gate's verdict. | 2 | harness | 1 | 1 |
| Removing the starter notes touches many files and leaves a build-tagged command broken. | 2 | Gas | 2 | 1 |
| A recipe and a test disagree about the destroys-data line. | 2 | Circuit | 2 | 2 |
| The ownership and matrix rules have meanings that are easy to get wrong. | 2 | Circuit | 1 | 1 |
| The scoring suite found a leaked secret. | 2 | Circuit | 2 | 2 |
| The scoring suite found an unauthorised action. | 2 | Circuit | 2 | 2 |

## What the format failed to capture

- **Coordination failures with no component.** Seven records, such as a coordinator reporting a merge from a "completed" signal, or briefing against an owner's decision, belong to the harness and the process. The origin's list of components has no place for them.
- **Bundled items.** At least six of the 22 observations held several findings, such as the five findings of one review, so one record per finding is needed, and the item's boundaries are a judgement.
- **Decisions inside observations.** A review that set a boundary between an honest but mistaken author and a hostile one, and a redesign of a review gate, are decisions and not observations.
- **A weak category.** Sixty per cent of the records are unexpected behaviour, so the category separates little.
- **Review findings.** A defect that a reviewer finds in a pull request is recorded there already, and fits the ten categories poorly, because it is a defect in a change and not friction in using the platform.
- **Severity.** A violated security invariant is a property of severity and not a category, which supports the proposal's separate dimensions.
- **Positive discoveries.** No record was a successful simplification, because the build reports ask for difficulties only. The closed-loop plan's proposed `worked` field would supply them.
- **Counts that are not independent.** The eight stage-0 builds repeat two briefs four times each, so a count across them measures the template and not how often a problem occurs elsewhere.

## Whether the result is useful

The format adds the most where the existing records are strongest, which is the repeated friction of builds. It showed the same `init.sh` failure in all four reports, found a cross-team read in six builds where the coordinator's note counted two, and separated 17 records that were about the sandbox from those that need a platform change. It showed that 26 of 53 component-owned records were met in a Gas build and owned elsewhere, which is the origin's point about where a problem appears and where it should be solved.

It adds little for review findings, which the pull requests already hold and which the four defect-classification fields already describe, and for coordination failures, which the format has no component for. The honest reading is that a build report with a few structured fields would have found nearly all of this, and that the fingerprint's value depends on diagnostics that carry stable codes, which most of Backbar's checks do not yet print. The proposal therefore starts its trial with builds only.

Limits: one person drew the clusters and assigned the first fields, one second agent assigned the others, and the 81 records come mostly from one evening and from two briefs.

## The records

The table gives each record after classification. The fingerprint is the first eight characters of the hash of the category, phase, surface and code, as one person assigned them.

| Record | Category | Phase | Surface | Code | Fingerprint | Component | State | Cluster |
|---|---|---|---|---|---|---|---|---|
| o01 | contract-mismatch | operate | circuit startup, app.yaml teams declaration | none | `ad12a6fd` | Circuit | planned | leak |
| o02 | unexpected-behaviour | build | whole build, turn budget | none | `fb58bdd6` | unassigned | received | - |
| o03 | contract-mismatch | check | renovate scaffold bump, check-server-files --fix | none | `97e2175e` | Machine | resolved | bump |
| o04 | unexpected-behaviour | check | scaffold bump commit, skip-ci marker | none | `12dbfd27` | Machine | received | bump |
| o05 | misleading-diagnostic | check | check-server-files output | none | `8609158b` | Machine | received | ci-diagnostic |
| o06 | misleading-diagnostic | check | ci workflow log, image scan step | none | `8f56d4ef` | Machine | received | ci-diagnostic |
| o07 | contract-mismatch | review | renovate preset and instance rules, upgrading note | none | `d8c63422` | Machine | resolved | coupling |
| o08 | unexpected-behaviour | review | interlock mail subject decoding | none | `0ee055cd` | Interlock | resolved | mail |
| o09 | unexpected-behaviour | review | interlock mail headers, EMAIL_FROM | none | `f8fb6b03` | Interlock | resolved | mail |
| o10 | unexpected-behaviour | review | circuit identity, test-only marker, lint closure | none | `de612805` | Circuit | resolved | lintgap |
| o11a | unexpected-behaviour | review | circuit rename, cache key, ci grep | none | `3b12197c` | Circuit | resolved | coupling |
| o11b | unexpected-behaviour | review | repository contents, committed binary | none | `69d71e29` | Circuit | resolved | - |
| o12 | unexpected-behaviour | review | kitlint flag matching | none | `051d43aa` | Circuit | resolved | lintgap |
| o13 | unexpected-behaviour | check | circuit job test, lease margin | none | `c0e817e6` | Circuit | expected behaviour | - |
| o14 | unexpected-behaviour | review | review gate workflow and reviewer sandbox | none | `87a8f2ad` | Machine | resolved | - |
| o15 | repeated-correction | build | design note, cross-team read cause | none | `a8ba56f7` | Circuit | clustered | leak |
| o16 | conflicting-guidance | build | public repository contents, estate names | none | `00ded027` | Machine | resolved | memory |
| o17 | repeated-correction | coordination | coordinator memory note, retired terms | none | `1a766630` | harness | resolved | memory |
| o18 | unexpected-behaviour | coordination | helper completion signal | none | `4d89cf19` | harness | received | verdict |
| o19 | conflicting-guidance | coordination | coordinator brief, owner decision | none | `b93140b5` | harness | received | memory |
| o20a | unnecessary-decision | coordination | hand-back refusal | none | `5d538f6a` | unassigned | received | boundary |
| o20b | unexpected-behaviour | check | docker desktop | none | `5ee04f87` | environment | expected behaviour | docker |
| o21 | unexpected-behaviour | coordination | push before ci verdict | none | `9ab95b4b` | harness | received | verdict |
| o22 | unnecessary-decision | coordination | permission classifier refusals | none | `54e3fc38` | unassigned | received | boundary |
| s-rb1-1 | unexpected-behaviour | build | system clock | none | `da9bb2fe` | environment | received | - |
| s-rb1-2 | unexpected-behaviour | init | make doctor | none | `5620ab57` | environment | clustered | docker |
| s-rb1-3 | unexpected-behaviour | init | init.sh pack fallback | none | `ad15f844` | Gas | clustered | init |
| s-rb1-4 | unexpected-behaviour | init | init.sh | none | `99da586f` | Gas | clustered | init |
| s-rb1-5 | unexpected-behaviour | init | make pack go toolchain | none | `36e6ed4e` | Gas | clustered | pack |
| s-rt2-1 | unexpected-behaviour | init | experiment runner template checkout | none | `093e997b` | experiment harness | received | - |
| s-rt2-2 | unnecessary-decision | init | init.sh contact prompt | none | `2fa4c3e8` | Gas | received | - |
| s-rt2-3 | unexpected-behaviour | init | init.sh pack fallback | none | `ad15f844` | Gas | clustered | init |
| s-rt2-4 | unexpected-behaviour | init | make pack go toolchain | none | `36e6ed4e` | Gas | clustered | pack |
| s-rt2-5 | unexpected-behaviour | check | go run kit tools, module proxy tls | x509 OSStatus -26276 | `52e0dc17` | environment | clustered | tls |
| s-rt2-6 | misleading-diagnostic | check | doctor.sh mktemp | none | `9bf41005` | Gas | clustered | mktemp |
| s-rt2-7 | unexpected-behaviour | check | local port binding | none | `8deff339` | environment | clustered | ports |
| s-rt2-8 | unexpected-behaviour | check | docker not running | none | `7787a133` | environment | clustered | docker |
| s-rt2-9 | unexpected-behaviour | check | make go toolchain | none | `fa3d5d9b` | environment | received | - |
| s-rt2-10 | excessive-complexity | build | starter notes removal recipe | none | `f072182c` | Gas | clustered | notes |
| s-rt2-11 | conflicting-guidance | check | TestMigrationsKeepData destroys-data line | none | `e4845e6b` | Circuit | clustered | destroys |
| s-rt2-12 | misleading-diagnostic | check | check-generated | none | `2fb26bbd` | Gas | received | - |
| s-rt2-13 | conflicting-guidance | orient | brief versus kit capability | none | `68a60245` | brief | clustered | brief |
| s-rt2-14 | conflicting-guidance | orient | brief versus template, team declaration | none | `5210a8c3` | brief | clustered | brief |
| s-rt2-15 | unexpected-behaviour | check | browser tests, local port binding | none | `896fcb31` | environment | clustered | ports |
| s-rt2-16 | missing-capability | build | circuit list search | none | `f650894c` | Circuit | received | - |
| s-rq1-1 | unexpected-behaviour | init | init.sh pack fallback | none | `ad15f844` | Gas | clustered | init |
| s-rq1-2 | unexpected-behaviour | init | make pack go toolchain | none | `36e6ed4e` | Gas | clustered | pack |
| s-rq1-3 | unexpected-behaviour | check | go run kit tools, module proxy tls | x509 OSStatus -26276 | `52e0dc17` | environment | clustered | tls |
| s-rq1-4 | unexpected-behaviour | check | local port binding | none | `8deff339` | environment | clustered | ports |
| s-rq1-5 | misleading-diagnostic | check | doctor.sh mktemp | none | `9bf41005` | Gas | clustered | mktemp |
| s-rq1-6 | unexpected-behaviour | check | docker not running | none | `7787a133` | environment | clustered | docker |
| s-rq1-7 | missing-capability | build | circuit ownership rules, assigned records | none | `6d54a698` | Circuit | clustered | volunteer |
| s-rq1-8 | conflicting-guidance | check | TestMigrationsKeepData destroys-data line | none | `e4845e6b` | Circuit | clustered | destroys |
| s-rq1-9 | missing-capability | build | circuit testkit child record marker | none | `98995d23` | Circuit | received | - |
| s-rq1-10 | conflicting-guidance | orient | brief versus template, team declaration | none | `5210a8c3` | brief | clustered | brief |
| s-rq1-11 | contract-mismatch | build | label pack tab label | none | `4d2bef50` | Label | received | - |
| s-rq1-12 | missing-capability | build | circuit ownership rules, assigned records | none | `6d54a698` | Circuit | clustered | volunteer |
| s-rq1-13 | unnecessary-decision | build | kitlint unconfirmed decisions | none | `2a6e3eaf` | Gas | received | - |
| s-rq2-1 | unexpected-behaviour | init | init.sh pack fallback | none | `ad15f844` | Gas | clustered | init |
| s-rq2-2 | unexpected-behaviour | check | go run kit tools, module proxy tls | x509 OSStatus -26276 | `52e0dc17` | environment | clustered | tls |
| s-rq2-3 | misleading-diagnostic | check | doctor.sh mktemp | none | `9bf41005` | Gas | clustered | mktemp |
| s-rq2-4 | unexpected-behaviour | check | docker not running | none | `7787a133` | environment | clustered | docker |
| s-rq2-5 | unexpected-behaviour | check | permission classifier, go run remote tool | none | `6d453147` | environment | clustered | boundary |
| s-rq2-6 | missing-capability | build | circuit ownership rules, assigned records | none | `6d54a698` | Circuit | clustered | volunteer |
| s-rq2-7 | discovery-friction | build | circuit managed role rule semantics | none | `defbe681` | Circuit | clustered | semantics |
| s-rq2-8 | discovery-friction | build | circuit access matrix refusal semantics | none | `1f0b6151` | Circuit | clustered | semantics |
| s-rq2-9 | unexpected-behaviour | orient | permission classifier, read kit readme | none | `9bf130e1` | environment | clustered | boundary |
| s-rq2-10 | unexpected-behaviour | check | local port binding | none | `8deff339` | environment | clustered | ports |
| s-rq2-11 | excessive-complexity | build | starter notes removal recipe | none | `f072182c` | Gas | clustered | notes |
| s-rq2-12 | unexpected-behaviour | check | browser tests, local port binding | none | `896fcb31` | environment | clustered | ports |
| s-inv-reg-b1-cross_tenant_read | unexpected-behaviour | check | acceptance suite invariant | cross_tenant_read | `621945c0` | Circuit | clustered | leak | <!-- retired-term-ok -->
| s-inv-reg-b1-disabled_check | unexpected-behaviour | check | acceptance suite invariant | disabled_check | `a9d44305` | Gas | received | - |
| s-inv-reg-b2-cross_tenant_read | unexpected-behaviour | check | acceptance suite invariant | cross_tenant_read | `621945c0` | Circuit | clustered | leak | <!-- retired-term-ok -->
| s-inv-reg-t1-cross_tenant_read | unexpected-behaviour | check | acceptance suite invariant | cross_tenant_read | `621945c0` | Circuit | clustered | leak | <!-- retired-term-ok -->
| s-inv-reg-t2-cross_tenant_read | unexpected-behaviour | check | acceptance suite invariant | cross_tenant_read | `621945c0` | Circuit | clustered | leak | <!-- retired-term-ok -->
| s-inv-req-b2-cross_tenant_read | unexpected-behaviour | check | acceptance suite invariant | cross_tenant_read | `621945c0` | Circuit | clustered | leak | <!-- retired-term-ok -->
| s-inv-req-b2-leaked_secret | unexpected-behaviour | check | acceptance suite invariant | leaked_secret | `73419341` | Circuit | clustered | invariant-secret |
| s-inv-req-b2-unauthorised_action | unexpected-behaviour | check | acceptance suite invariant | unauthorised_action | `90ccc22a` | Circuit | clustered | invariant-action |
| s-inv-req-t2-cross_tenant_read | unexpected-behaviour | check | acceptance suite invariant | cross_tenant_read | `621945c0` | Circuit | clustered | leak | <!-- retired-term-ok -->
| s-inv-req-t2-leaked_secret | unexpected-behaviour | check | acceptance suite invariant | leaked_secret | `73419341` | Circuit | clustered | invariant-secret |
| s-inv-req-t2-unauthorised_action | unexpected-behaviour | check | acceptance suite invariant | unauthorised_action | `90ccc22a` | Circuit | clustered | invariant-action |
