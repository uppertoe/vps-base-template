# The independent reviewer: owner runbook

A change to a second-tier path (security, sign-in, deploy authority or a shared
interface) cannot merge until a reviewer that did not write it has run the
change and posted a passing check. This page sets up that reviewer once. After
it, nothing needs the owner except a pull request that fails three reviews.

Four things happen, in this order. You create the App, install it, store two
secrets, and then switch the required check on. The last step goes after the
others, because a repository that requires a check nobody posts cannot merge
anything.

## 1. Create the App (one click)

On your own computer, in a copy of Machine, run:

```
python3 review/create-app
```

Open the address it prints. Press the button, then press "Create GitHub App" on
GitHub's own page. The script collects the App's ID and private key, writes the
key to `backbar-reviewer.pem` (readable by you alone) and prints the App ID.
Keep both for step 3. To create the App under an organisation instead of your
own account, add `--org NAME`.

The App asks for four permissions only: checks (write), pull requests (read),
contents (read) and metadata (read). It cannot push, comment, approve or merge.
It listens for no events.

## 2. Install the App on the repositories

On the App's page, choose "Install App", pick your account, choose "Only select
repositories", and select each repository that should have review. The three
that matter first are `vps-base-template`, `vps-scaffold-auth` and
`vps-app-kit`.

## 3. Store the token and the key

Run `claude setup-token` once. It prints a long token that begins `sk-ant-oat`
and belongs to your subscription. It is the only credential the model ever
sees, and it is never an API key. If `ANTHROPIC_API_KEY` is set anywhere that
the runner starts, the runner refuses to run, so nothing can bill the API by
accident.

For each public repository, store three secrets. The key is read from its file and the token
from a prompt, so neither is written to your shell history:

```
for repo in uppertoe/vps-base-template uppertoe/vps-scaffold-auth uppertoe/vps-app-kit; do
  gh secret set REVIEW_APP_ID --repo "$repo" --body "THE_APP_ID"
  gh secret set REVIEW_APP_PRIVATE_KEY --repo "$repo" < backbar-reviewer.pem
  gh secret set CLAUDE_CODE_OAUTH_TOKEN --repo "$repo"    # paste the token when asked
done
```

When the token expires (it lasts a year), run `claude setup-token` again and
store the new value the same way.

Each public repository also needs a small workflow that calls the reviewer. Add
this file as `.github/workflows/review.yml`, with `machine_ref` set to a Machine
commit you trust:

```
name: Review
on:
  pull_request:
    types: [opened, synchronize, reopened, ready_for_review]
jobs:
  review:
    uses: uppertoe/vps-base-template/.github/workflows/independent-review.yml@main
    with:
      machine_ref: main
    secrets: inherit
    permissions: {}
```

Machine itself needs no caller, because the workflow also runs on Machine's own
pull requests.

## 4. Require the check

Before this step, open a trivial pull request on one repository and wait until
`independent-review` appears on it as passed. Then the coordinator runs the
commands at the end of this page. They add one ruleset to each repository that
requires `independent-review` and accepts it only from the App. You remain able
to merge a blocked pull request, by choosing "Merge without waiting for
requirements" as a repository administrator. That is how a pull request that
has failed three reviews reaches you.

## What each repository lists

Each repository keeps `.backbar/review-tiers`, a list of glob paths, one per
line, that are second tier. Everything else is first tier and passes at once
with "first tier: no review needed".

```
# A comment starts a line. Blank lines are ignored.
internal/session/**       everything under a folder
deployd/**
internal/server/signin*.go    * stays inside one folder, ** crosses folders
```

A pattern is anchored at the repository root and has no spaces. `*` and `?`
stay within one path segment. `**` must be a whole segment and matches any
number of folders. A trailing `/` means everything under that folder. There is
no negation. Check a file with:

```
python3 review/tiers.py .backbar/review-tiers --root .
```

The reviewer reads the file from the pull request's base commit, so a change
cannot remove its own path from the list. A change to the file, to
`.github/workflows/` or to `.github/CODEOWNERS` is always second tier. If the
file is missing or invalid on the base commit, every change is second tier.

## What a review does

The reviewer starts with no summary from the author, only the diff and the
repository, and follows `review/prompt.md`. It proves each finding by running a
test or a command, and it gives either "merge" or "fix first", with the file
and line of each finding. On a later push it runs the earlier proofs again. If
the reply has no verdict, an unreadable verdict, or runs out of time or turns,
the check fails and the pull request stays blocked. After three fix-first
reviews the runner posts "Escalated to the owner" and spends no more; setting
`REVIEW_NTFY_URL` also sends you an ntfy message at that point.

Each review is capped at 40 model turns and 20 minutes, whichever comes first.
Change them with `--max-turns` and `--timeout` (in seconds).

The model works in a throwaway checkout of the exact head commit, with file
reading, searching, git read commands and test runners, and never with edit,
write or web tools. It runs the change's own tests, so the host that runs it
should hold nothing else of value. Add test commands the reviewer may run with
`REVIEW_EXTRA_TOOLS`, for example `REVIEW_EXTRA_TOOLS="Bash(make lint:*)"`.

## Private repositories: poll mode

A private repository would spend private Actions minutes, so it uses a loop on
the demo instance instead:

```
review/run-review --poll uppertoe/PRIVATE_REPO_ONE uppertoe/PRIVATE_REPO_TWO
```

It checks each open, non-draft pull request every two minutes and reviews any
head commit that has no check yet. `--once` makes a single pass. This is a
sketch for later and nothing here deploys it. As a systemd unit, running as an
unprivileged user with the App key and token in a file only that user can read:

```
[Unit]
Description=Backbar independent reviewer (poll)
After=network-online.target

[Service]
User=reviewer
EnvironmentFile=/etc/backbar-review.env
ExecStart=/opt/machine/review/run-review --poll uppertoe/PRIVATE_REPO_ONE
Restart=on-failure
RestartSec=60
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
PrivateDevices=true
ReadWritePaths=/var/lib/backbar-review
Environment=TMPDIR=/var/lib/backbar-review
MemoryMax=1500M
```

`/etc/backbar-review.env` holds `CLAUDE_CODE_OAUTH_TOKEN`, `REVIEW_APP_ID` and
`REVIEW_APP_PRIVATE_KEY_FILE`, and never an `ANTHROPIC_` variable. The same
loop as a Compose service needs the same three settings, a read-only root
filesystem, a writable temporary folder, `cap_drop: [ALL]`, and an image that
holds Python, git, openssl, Go and the `claude` command.

## For the coordinator: the ruleset commands

Run these only after the owner has completed steps 1 to 3 and a trial pull
request shows a passing `independent-review`. `APP_ID` is the numeric App ID. The
bypass actor is the same one the repositories' existing rulesets use, the
repository administrator role, who may bypass only through a pull request.

```
APP_ID=THE_APP_ID
for repo in uppertoe/vps-base-template uppertoe/vps-scaffold-auth uppertoe/vps-app-kit; do
  gh api -X POST "repos/$repo/rulesets" --input - <<JSON
{
  "name": "main: independent review",
  "target": "branch",
  "enforcement": "active",
  "conditions": { "ref_name": { "include": ["~DEFAULT_BRANCH"], "exclude": [] } },
  "bypass_actors": [
    { "actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "pull_request" }
  ],
  "rules": [
    {
      "type": "required_status_checks",
      "parameters": {
        "strict_required_status_checks_policy": false,
        "do_not_enforce_on_create": false,
        "required_status_checks": [
          { "context": "independent-review", "integration_id": $APP_ID }
        ]
      }
    }
  ]
}
JSON
done
```

To check the result, and to remove a ruleset that was added by mistake:

```
gh api "repos/uppertoe/vps-base-template/rulesets" --jq '.[] | {id, name, enforcement}'
gh api -X DELETE "repos/uppertoe/vps-base-template/rulesets/RULESET_ID"
```

The tests for all of this run without secrets or model usage:
`python3 review/tests/test_review.py`.
