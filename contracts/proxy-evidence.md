# Incoming proxy: draft evidence summary

This is a documentation summary of existing source review and ordinary public-response observations. It is not a completed conformance suite, a frozen contract or permission to change production routes. The twelve original clauses remain verbatim in [the draft contract](proxy.md), beside explicitly proposed revisions. Approval of the principle decision did not approve these revisions or establish conformance.

## Observations and their limits

The source map uses public Machine commit `55b58661f03fd92c0b1b99015703e0072ece76bc`. The operational audit separately identified Machine `4371be7d550aa7685b07cec4522c4b268d96cbff` in the inspected deployment source. Those references are not evidence that every source behavior was exercised. Private operational endpoints, deployment identifiers and raw receipts are omitted here.

The coordinator made ordinary unauthenticated HEAD requests at **2026-12-10 23:23:04 UTC**, with normal TLS verification, no custom identity headers and no redirect following. A later ordinary unauthenticated GET at **2026-12-10 23:36:30 UTC** used normal TLS verification and no custom headers. This summary's author read those receipts and did not repeat the requests.

| Observation | Finding against the starting clauses | Limit |
| --- | --- | --- |
| Two sampled HTTP origins returned 308 to HTTPS, without the four baseline security headers. | P8's original every-response wording fails for these redirects. | Appropriate HTTP-versus-HTTPS header scope remains an explicit contract question. |
| A sampled application HTTPS response returned 200 with HSTS, nosniff, a referrer policy and DENY framing. | Baseline present for this response. | One successful response does not establish P1/P2/P8 across routes or response classes. |
| A sampled unavailable gateway HTTPS response returned 502 without HSTS or the other three baseline headers. | The HTTPS HSTS part of P2 and baseline requirement of P8 fail for this response. | Error responses remain in the proposed requirement; this failure is not converted to an exception. |
| The later GET to that unavailable gateway returned 502 and **0 body bytes**. | P9's requested plain error page is absent. | An empty body discloses no body detail, but does not satisfy the separate page requirement. Body-size limits and timeouts were not measured. |
| Static review found a public gateway route without the reserved-header stripping import. | P3 has a static scope gap. | No identity acceptance, spoofing or bypass result is claimed. |
| Static review found deliberately declared service links and sensitive-route access-log exclusions. | Original P7/P10 wording conflicts with intentional policy. | Proposed scope revisions require review; privacy protections must not be removed to satisfy universal logging wording. |

A preliminary local TLS-client failure is retained in private evidence but is not counted as a platform fault: a separate certificate-validating system client received the responses above. The unavailable service's source-level setup explanation does not turn a failed response into a passing contract result.

## Clause status

The complete proposed wording is in the draft contract; this table records its evidence state rather than replacing a clause.

| Clause | Current evidence or unresolved requirement |
| --- | --- |
| P1 | Limited ordinary-route observation; complete host/path and undeclared-host coverage unverified. |
| P2 | Sampled redirect behavior observed; HTTPS-error HSTS failure observed; TLS minimum and control-traffic scope unresolved. |
| P3 | Static stripping gap; exact identity vocabulary and all-route behavior unresolved. |
| P4 | Trusted-field completeness and unchanged values retained in the draft; precise fields, access cases and sign-in behavior require agreement and evidence. |
| P5 | Subject of domain restriction unresolved. |
| P6 | Protected upstream non-delivery remains required; the public 502 is not evidence of this behavior. |
| P7 | Proposed correction for declared service links; runtime isolation unverified. |
| P8 | Sampled redirect and HTTPS-error failures; exact baseline/override scope still needs review. |
| P9 | Empty-error-body failure observed; status/body specification and size/timeout values unresolved. |
| P10 | Proposed privacy exclusions; exact consumer fields and eligible request classes unresolved. |
| P11 | No in-flight reconfiguration observation; lifecycle and observation window unresolved. |
| P12 | Workload, limits and headroom unset; no proxy-only baseline measured. |

## Execution state

| Measure | State |
| --- | --- |
| New conformance suite | NOT RUN |
| Mutation checks | NOT RUN |
| Conformance-suite runtime | NOT RUN |
| Proxy budget | NOT MEASURED |
| Neutral-format coverage | NOT CALCULATED |

These states are not zero counts, percentages or passes. Ordinary response samples do not change them. No seam is marked suite running. The proposed register remains draft metadata; no adapter, unsupported `satisfies` field, replacement support promise or pre-1.0 compatibility promise is introduced.
