## 2026-12-09 — A scaffold bump moves the workflow pins itself

Auto-apply: yes

A Renovate pull request that moves the `scaffold` submodule used to fail the
drift check in `check-server-files.sh`. The callers `ci.yml` and
`secret-scan.yml` name the scaffold commit, and the repair, `check-server-files.sh
--fix`, runs as a post-upgrade command that the hosted Renovate app does not
allow. The shared preset (`renovate/server.json5`) now holds a custom manager
that moves the commit in both callers, and another that moves the preset's
release tag, in the same pull request as the submodule, so a bump passes
without a command. The two callers are no longer in the preset's `ignorePaths`.

`check-server-files.sh` now fails a server whose Renovate config ignores
`ci.yml` or `secret-scan.yml`, or has no manager for the commit, and says how to
correct it. Its verdict is printed last, with the one command that repairs it.

A server that extends the preset does one thing, once. The first scaffold bump
that reaches a release holding this change still fails, because the server's
preset tag is the old one and Renovate reads the preset as it was at that tag. On
that bump's branch, run `bash scripts/check-server-files.sh --fix`, then review
and commit. That writes the new tag, and every later bump is green on its own.

A server with its own copy of the rules (not extending the preset) makes one
change in `renovate.json5`, in the same commit as the bump: remove `ci.yml` and
`secret-scan.yml` from `ignorePaths`, and add the custom manager named "The
scaffold commit in the CI and secret scan callers" from `renovate/server.json5`.
Extending the preset is simpler, and docs/12 ("Moving a server to the preset")
lists the steps.
