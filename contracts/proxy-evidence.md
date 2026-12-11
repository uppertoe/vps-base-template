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

## Public native CI trial

GitHub Actions ran the ordinary fixture on an Ubuntu 24.04 GitHub-hosted VM on **2026-12-11 at 01:58:10 UTC**. It used signed commit `a45d23a1c59cdf22bc31183493f7cc6448c793b2`, tree `435394a6cb3de2ec3f25a8fd79bc1bf6e0b6b059` and `caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0`. Docker 28.0.4 ran the Linux amd64 image. The observer used Python 3.12.3 and OpenSSL 3.0.13. [GitHub Actions run 48694360340](https://github.com/uppertoe/vps-base-template/actions/runs/48694360340)

The fixture validated its assembled configuration and recorded **13 passes, 4 failures and 1 unsupported subcase**. The workflow failed. Execution took 5.9873 seconds and cleanup took 0.1909 seconds. Cleanup removed both fixture containers and their network. These measurements cover the harness run and cleanup.

| Clause | Pass | Fail | Unsupported | What the fixture observed |
| --- | ---: | ---: | ---: | --- |
| P1 | 6 | 0 | 0 | Exact, retained-prefix and stripped-prefix routing, second public host, missing path and unknown HTTP host. |
| P2 | 3 | 1 | 1 | HTTP redirected to the intended HTTPS location. TLS 1.2 and 1.3 negotiated with hostname and certificate validation. The HTTPS 502 had no HSTS, and the client could not offer TLS 1.1. Server refusal below TLS 1.2 remains unverified. |
| P8 | 4 | 2 | 0 | Four successful HTTPS routes carried the baseline. The HTTP 308 failed the starting every-response baseline, and the HTTPS 502 failed the error-response baseline. |
| P9 | 0 | 1 | 0 | The unavailable-origin HTTPS response was 502 with 0 body bytes. The required nonempty generic error page was absent. |

The three-day artifact contains `receipt.json`, SHA-256 `199f2502f798dfa21d9aa3dcee0ae3ffa0e8406970e861d0423a80b6d8c65b7a`. The downloaded artifact ZIP has SHA-256 `6265f9aa9234e5f10319dc57e935c1134c59f884e36399c38517476b7dba96a7`.

| Reproduction input or generated fixture | SHA-256 |
| --- | --- |
| `routes.json` | `dfbc3ff3737cb4a6e599f58c11890842ab65bfe13b05ec862276d1660e9e0983` |
| Rendered `apps.caddy` | `1542cc5b10e73f136e2bc0a0b576b50e56e8a2ba2bbf1c4e46e6a9c447023d1b` |
| Assembled `Caddyfile` | `175b9d36dcc09f31ffba23ade87c9140e495a7cd752f02c4906689864bdb23c0` |

The trial used the [public workflow at the exact commit](https://github.com/uppertoe/vps-base-template/blob/a45d23a1c59cdf22bc31183493f7cc6448c793b2/.github/workflows/proxy-conformance-trial.yml) and the [native fixture instructions](../docker/tests/proxy-conformance/README.md). Earlier trials ended with zero clause observations.

| Trial | Last recorded prerequisite or readiness result |
| --- | --- |
| Two local Docker Desktop attempts | The internal-only network had no published port mappings. |
| [48688282433](https://github.com/uppertoe/vps-base-template/actions/runs/48688282433) | Daemon peer rejected before the image pull. No receipt produced. |
| [48689393950](https://github.com/uppertoe/vps-base-template/actions/runs/48689393950) | Diagnostic receipt identified root-owned systemd PID 1 as the socket peer. The existing controller check rejected it. |
| [48691702376](https://github.com/uppertoe/vps-base-template/actions/runs/48691702376) | Activation proof stopped at unique-listener selection. The parser retained the socket-table line terminator in the path. |
| [48692469123](https://github.com/uppertoe/vps-base-template/actions/runs/48692469123) | Verified daemon, image, bridge and membership. The fixture exhausted readiness attempts and cleanup removed all three resources. |
| [48693250343](https://github.com/uppertoe/vps-base-template/actions/runs/48693250343) | All 40 public CA copies failed, before bound TCP readiness. Both containers were running at inspection and cleanup removed all three resources. |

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
| Partial public native trial | Executed for selected P1/P2/P8/P9 cases. Failed with 13 passes, 4 failures and 1 unsupported subcase. |
| Mutation checks | NOT RUN |
| Full contract suite and runtime | Unverified. Partial trial execution and cleanup durations are recorded above. |
| Proxy budget | NOT MEASURED |
| Semantic and production neutral-format coverage | NOT CALCULATED |

A separate static inventory at Machine commit `b150bca9f963919d9c5c9095bd0faa2d28308a92` counted 41 top-level site blocks across 28 tracked `.caddy` files under `docker/tests/fixtures/server-shapes/`. Each site declaration counted once and reusable snippets were excluded. After substituting the synthetic host and upstream, **1 of 41** matched the whole single-host public block shape and **2 of 41** matched the proxy body shape. The second body belongs to a grouped-host declaration. The counts describe checked-in fixture shapes. Semantic equivalence and production representation remain unmeasured. [Single-host fixture](https://github.com/uppertoe/vps-base-template/blob/b150bca9f963919d9c5c9095bd0faa2d28308a92/docker/tests/fixtures/server-shapes/server1/apps/ntfy/ntfy.caddy) · [Grouped-host fixture](https://github.com/uppertoe/vps-base-template/blob/b150bca9f963919d9c5c9095bd0faa2d28308a92/docker/tests/fixtures/server-shapes/server4/apps/ntfy/ntfy.caddy)

The reverse-proxy seam retains its draft contract status. Its evidence covers selected ordinary P1/P2/P8/P9 scenarios. Full clause coverage and replacement support remain unverified. The Machine capability manifest records the trial as a supporting control using the existing schema. Contract-version `satisfies` support remains unimplemented. The control declares no contract satisfaction.
