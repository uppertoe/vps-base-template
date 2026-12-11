# Incoming proxy contract — draft

This is a proposed draft contract, not a frozen interface or a result. The principle decision was approved separately. P5, the P3/P4 identity vocabulary, P9 limits, Monitor's P10 fields and P12 numbers remain unresolved. A partial public native trial exercised ordinary P1/P2/P8/P9 cases. Mutation checks and budget measurements remain pending.

The reviewed public Machine source is commit `55b58661f03fd92c0b1b99015703e0072ece76bc`. The source map below points to that revision. The accompanying [evidence summary](proxy-evidence.md) records the coordinator's sampled responses and the partial native trial with its exact source and result. The earlier operational receipts remain private. The evidence summary links to the public synthetic fixture run and identifies its receipt by hash. Static source findings are not operational proof.

## Proposed clauses

| ID | Kind | Proposed observable property | Difference from starting draft / current evidence |
| --- | --- | --- | --- |
| P1 | behaviour | A request to a declared host and matched path reaches the declared upstream with the declared path treatment. An undeclared host reaches no application. | Explicitly accounts for exact/prefix matching and rewrites. The native trial covered selected public routes and an unknown HTTP host. Wider route and host coverage is unverified. |
| P2 | security | HTTP content requests redirect to the corresponding HTTPS origin. HTTPS responses carry the agreed HSTS policy, and connections below TLS 1.2 are refused. | Keep the HTTPS HSTS requirement, including error responses. The coordinator reports an HTTPS gateway 502 without HSTS: a failure against this clause, not an exemption. Certificate provisioning/control traffic needs explicit scope before freezing. TLS minimum remains unverified. |
| P3 | security | Before an upstream receives a request, client-originated values in the agreed identity-header set are removed. Public routes receive no trusted identity; guarded routes receive identity only through P4. Gateway session credentials are not forwarded to ordinary app upstreams. | Covers the existing cookie boundary as well as headers. The exact header set must be frozen from current auth and Circuit contracts; do not guess separate team/signature names. The coordinator reports a public gateway route without the stripping import; that is a static scope gap, not a demonstrated spoofing result. No spoof probe is requested. |
| P4 | security | A guarded operation reaches its upstream only after the identity service approves the declared application and required access policy. A request needing sign-in receives the documented sign-in response. Every contract-defined identity field supplied by the trusted identity service arrives at the upstream with the same value, without client overrides; no identity fields outside that contract are propagated. | Replaces unrestricted 'exactly all headers' with a reviewed field contract. The guard supports declared role/person/network/card distinctions; the fixture grammar must not silently erase them. Runtime unverified. |
| P5 | security | A domain restriction admits only its declared domain set. | Not ready to freeze: identify whether the promised restriction is on request hosts, user identity domains or a different subject. Current host-to-gateway selection is not evidence of user-domain admission. Keep this unresolved rather than deleting the clause or relabelling another feature as its implementation. |
| P6 | security | An identity-service transport failure or error response never authorises a guarded upstream request. | Requirement unchanged; current behavior runtime-unverified. |
| P7 | security | Each proxy-facing application network has one application service. Applications have no undeclared direct inter-app connectivity; explicitly declared service links and membership-service networks remain confined to their named participants and purpose. | Corrects the starting absolute prohibition to match documented, intentional links. Joint proxy/deployment boundary, not a guarantee the proxy alone enforces. No connectivity test was executed. |
| P8 | security | In-scope HTTPS responses, including generated error responses, carry the agreed security-header baseline; explicitly reviewed route policies state any permitted value overrides. | Keep error coverage rather than narrowing to successful responses. The coordinator reports a gateway HTTPS 502 missing all four baseline headers: failed against the draft requirement. HTTP redirect response headers are separately scoped in P2; the original 'every response' also fails on the reported HTTP redirects. Existing set-if-absent behavior is recorded, not equated with enforced header values. |
| P9 | behaviour | An unavailable upstream yields a plain, generic error page without internal upstream details. Each route's declared body-size and timeout limits are observed. | An ordinary certificate-validated GET at 2026-12-10 23:36:30 UTC returned 502 with an empty body (0 bytes). The plain error page is absent in this sample: a failure, not a proposed exemption. Body-size limits and timeouts remain unverified; their declared values and measurement still need definition. |
| P10 | behaviour | Each eligible completed request emits one structured access record at the declared output, containing the agreed consumer fields. Explicitly enumerated sensitive-route exclusions suppress records that would expose credentials; permitted records redact credential-bearing fields. | Corrects original every-request wording to retain intentional privacy protection. Current auth fixtures deliberately omit sensitive-token routes. Do not remove those omissions to pass a test. Pin Monitor's actual parser before defining exact fields and define treatment of redirects, failed TLS/control traffic and cancellations. No new line-count test run. |
| P11 | behaviour | A declared route update takes effect without interrupting requests already in flight. | Define update lifecycle and observation window; existing graceful-retarget source is supporting evidence, not a runtime proof. Test observations stay outside the implementation management API. |
| P12 | budget | Under the frozen workload on a measured 1 GB host, idle memory and proxy-added p95 latency at the stated request rate remain within the reviewed limits. | Limits and headroom are unset until reference measurement. The partial trial duration supplies no proxy budget measurement. |

## Starting clauses retained for review

The starting list is retained verbatim. The proposed revisions above explicitly distinguish intentional contract corrections from failures against the starting requirement.

| Clause | Kind | Property |
|---|---|---|
| P1 | behaviour | Each declared host and path reaches its declared upstream. An undeclared host reaches no app. |
| P2 | security | Only HTTPS serves content. HTTP redirects to HTTPS. HSTS is sent. TLS 1.2 is the minimum. |
| P3 | security | On every route, public or protected, client-supplied identity headers (`Remote-User`, `Remote-Email`, `Remote-Groups`, and the team and signature headers) are removed before the request reaches the upstream. |
| P4 | security | A protected route never reaches its upstream without the identity service's approval. An unauthenticated request is sent to sign-in. An approved request arrives carrying exactly the identity headers the identity service supplied. |
| P5 | security | A domain-restricted route admits only the listed domains. |
| P6 | security | If the identity service is down or returns an error, protected routes refuse. They never pass the request through. |
| P7 | security | Each upstream shares a network only with the proxy. A probe from one app cannot reach another app. |
| P8 | security | The baseline security headers are present on every response. |
| P9 | behaviour | When an upstream is down, the proxy returns a plain error page that reveals nothing about the upstream. Body-size limits and timeouts are enforced as declared. |
| P10 | behaviour | Each request writes one access-log line, at the declared path, with the fields Monitor reads. |
| P11 | behaviour | Changing the route set takes effect without dropping in-flight requests. |
| P12 | budget | Idle memory, and the added p95 latency at a stated request rate on a 1 GB server, stay within limits. Measure Caddy first and set each limit with headroom. |

## Source map and limits

- Routing and generated baseline headers: `docker/render-caddy-routes.sh`; existing signed-out route checks: `docker/check-routes.sh`. Those checks do not prove that all approved identities reach their allowed operations.
- Auth behavior and snippets: `docs/07-auth.md` and `docker/tests/fixtures/server-shapes/server1/apps/auth/auth.caddy`. The fixture catalogue is not a deployed auth-source attestation.
- Network boundaries and declared exceptions: `docs/08-security-model.md`, `docker/render-app-links.py` and the renderer's per-app/members networks. The initial absolute P7 wording excludes legitimate documented links.
- Log policy: the renderer's JSON output, privacy filters and fixture `log_skip`; `docs/08-security-model.md` describes rotation. Exact Monitor field requirements must come from its pinned parser. P10 cannot require logging credential-bearing paths that policy deliberately suppresses.
- Reconfiguration: `deployd/internal/system/caddy.go` and `docker/run-caddy.sh`. The reference adapter may manage lifecycle using native mechanisms; the black-box tests observe only the declared public interfaces and output.
- Budgets: `docker/caddy.base.yml` and `docker/run-caddy.sh` provide configured limits and historical context, not a fresh P12 benchmark.

## Evidence state

The coordinator reports a successful ordinary HTTPS response with the baseline headers, an HTTPS gateway error response without that baseline or HSTS, and ordinary HTTP redirects without the baseline. These observations fail the starting blanket P8 claim and the HTTPS HSTS part of P2; do not narrow the chosen error-response requirement merely to make them pass. The accompanying evidence summary records those response classes and times. A later ordinary GET returned an empty 502 body, failing the P9 plain-error-page expectation for that sample. These are bounded observations, not a conformance-suite result. A separately failed local TLS client is not treated as a platform fault where a certificate-validating client succeeded.

An observed missing strip import is a static scope gap, not proof that an upstream accepted untrusted identity. No such runtime probe is claimed. The [partial public CI trial](proxy-evidence.md#public-native-ci-trial) reported 13 passing, 4 failing and 1 unsupported subcase. It preserves the redirect, HTTPS error and empty page failures and leaves the minimum TLS claim unverified. Full clause coverage, mutant checks and proxy budget measurements remain unverified.

The proposed neutral route fixture covers neither every existing snippet nor a production migration. Exact paths, rewrites, role/person/card distinctions, headers, error routes, logging exclusions and lifecycle behavior require an explicit coverage inventory. Production declarations remain unchanged. Any future execution is separately reviewed within its allowed scope; this draft supplies no bypass workflow, intrusion probe or executable offensive test.

## Register integration

The proposed `seams.yaml` records draft/no-contract states. Unknown replacement flags stay null until decided; null is not permission or a compatibility promise. The container runtime is explicitly closed before 1.0.

Circuit commit `80f41e960e63e00c378abdbd99df57f00ca05644` has no `satisfies` capability field and parses with strict known-field checking. No unsupported field is added here. A reviewed schema change must distinguish a contract declaration from evidence of satisfaction, and its released parser must be available before a manifest depends on it.
