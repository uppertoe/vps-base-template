---
title: How a change reaches a server
summary: The path from a signed push to running containers, how root verifies and exports each release, how Renovate keeps images and the scaffold current, and why the host layer waits for a person.
weight: 3
lastmod: 2026-12-05
---

## Two lanes

A change to a server travels by one of two lanes, and only one of them is
automatic.

| Lane | What travels by it | How it is applied |
|---|---|---|
| Compose and Caddy | App images, routes, encrypted settings, the Caddy base, the route renderer and the scaffold pointer itself | A push to the server repository's main branch deploys within a minute or two, through the release tree described below. |
| The host | Hardening roles, timers, host scripts and the deploy wrapper | An operator runs the site play. Nothing on this lane is applied unattended. |

The host lane waits for a person because a role change can carry an action
that only an operator can take, such as a new setting the inventory must
supply or a one-way migration. The scaffold sends a "Host play due" alert
when a deploy has moved the scaffold pointer past the version that the last
site play applied, and repeats it weekly until the play has been run. The
scaffold's `UPGRADING.md` records the actions that each change needs.

## From push to deploy

A server repository's CI runs on every pull request and on every push to
main. The checks come from the scaffold, so they are the same on every
server: the image pins, the rendered Caddy bundle against its sources, the
section 5 rules on every container, a smoke test that starts the stack, the
gateway's own test suite against the server's guards, a container scan,
a secret scan, and a check that the encrypted settings really are encrypted.

When a commit reaches main, a small workflow sends a ping to an unguessable
topic on the server's own ntfy. A service on the server listens on that
topic and starts the deploy. The ping carries no authority: it never says
what to deploy, only that the server should look now, so a forged or
repeated ping can cause at most a fetch that finds nothing new. A daily
timer starts the same deploy in case a ping is missed.

## The release tree

The deploy runs as root, one deploy at a time, and uses only files that root
owns. The account that people use to deploy cannot write to anything the
deploy reads.

1. Root fetches the server repository into a mirror of its own, with a
   read-only deploy key that only root can read.
2. Root takes the fetched tip as the commit to deploy and verifies its
   signature against trust stores that only root can change. A commit signed
   by an operator's registered key passes, and so does a merge made by
   GitHub itself. An unsigned commit is refused, and the refusal raises an
   alert.
3. Root refuses a commit that does not descend from the last one deployed,
   so an older signed commit cannot be brought back by moving the branch.
4. Root fetches the scaffold commit that the verified commit records, and
   exports both into a new release directory, every file root-owned.
5. Root decrypts the encrypted settings into the release, as described
   below, and installs the backup settings.
6. Root pulls the new images while the old release is still running, so an
   unreachable registry fails the deploy with nothing changed.
7. Root switches the link `/opt/deploy` to the new release in one rename, so
   the server never runs a half-updated tree.
8. Root runs each app's deploy hook, brings up only the services whose
   settings or mounted files changed, and waits for them to become healthy.
9. Root asks the local Caddy for every site and checks that each answers as
   its access rules declare.

The current release and the two before it are kept. If anything fails
before the switch, the previous release is still live and nothing has been
restarted. A release never changes after it has been exported, and a daily
check compares the live release with the record made when it was prepared.

## When a deploy goes wrong

If the checks in step 9 fail and the deploy changed only routes,
configuration or settings, the wrapper switches back to the previous
release, brings it up, checks it, and holds the failed commit so that the
next automatic deploy does not bring it straight back. One alert names the
failing sites and says that the previous release is live again.

If the deploy changed an image or a deploy hook, the wrapper does not roll
back by itself. A new image or hook may already have migrated data in a way
that the previous release cannot read, so the deploy stays live, the alert
gives the reason, and the operator decides between rolling back and fixing
forward. An operator can roll back at any time with one command, which needs
no access to GitHub.

## Settings and secrets

Every app's settings live in the server repository, encrypted with SOPS to
age keys. Each server has its own key, held by root on that server alone.
The owner holds a second key for editing, and a third key for recovery is
kept offline. No private key is ever placed in a repository, in CI or on the
update bot. A setting is changed on the owner's laptop with a helper script
that never prints the value, then committed, signed and pushed. The deploy
decrypts each file into the release, readable by root alone, and compose
recreates the app whose settings changed. If any file fails to decrypt, the
deploy stops before any container is touched.

Because the settings travel in signed commits, every change to a secret has
an author, a date and a history, and a rebuilt server needs only the
repository and one of the owner's keys. Journal Watch has not yet adopted
SOPS and still keeps its settings on the server.

## Renovate

Renovate, run by a self-hosted runner for the whole fleet, keeps the pinned
images and the scaffold pointer current. It opens a pull request for each
new image digest and each scaffold commit, and the server's CI checks each
pull request.
When every check has passed, a workflow in the server repository merges the
pull request, provided Renovate marked it for automatic merging, and the
merge deploys like any other push. A version bump waits three days before
Renovate proposes it, so that a poisoned release can be withdrawn upstream
first. A digest bump has no such wait, because Renovate cannot date a
digest.

A first-party app reaches the servers faster. When the app's CI publishes a
new image, it asks the runner to run Renovate across the server
repositories at once, and the new digest is usually live about fifteen
minutes after the app's push. A server whose first-party image has been
waiting longer than it should raises an alert.

When Renovate moves the scaffold pointer, it also refreshes the files that
every server carries from the scaffold, as [Starting a
server](starting-a-server.md) explains, so the pull request arrives
complete.

## What is trusted rather than checked

Anyone who can merge to a server repository's main branch can run code as
root on that server, because the deploy runs each app's hook as root. The
signature check moves part of the guard onto the server itself, but a merge
made through GitHub's own interface carries GitHub's signature whoever made
it. The security of the GitHub accounts and tokens with write access is
therefore part of each server's security, and the scaffold's access-model
document says so plainly.
