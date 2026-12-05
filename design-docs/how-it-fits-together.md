---
title: How it fits together
summary: The layers from the shared scaffold to a single tool, what runs on every server, and one diagram of the parts.
weight: 1
lastmod: 2026-12-05
---

## The layers

A server is assembled from three layers, and each layer has one home.

| Layer | Where it lives | What it holds |
|---|---|---|
| The scaffold | `vps-base-template` | The Ansible roles that harden and equip the host, the base Caddy service and its renderer, the deploy wrapper and release tree, the backup, log-export and alerting jobs, the audits, the checks that every server's CI runs, and the detailed runbooks. |
| The server repository | One repository per server, made from `server-instance-template` | The tools that server runs, the Caddy snippet of each tool with its roles, the encrypted settings, the backup definitions, the inventory's choices and the filled-in compliance pack. |
| A tool | Its own repository | The tool's code and its container image, or the pages of a static site. An app made from the app template also carries its own Caddy snippet, generated from its routes. |

The scaffold sits inside each server repository as a Git submodule called
`scaffold/`. The server repository therefore records the exact scaffold
version that the server runs, and a fix to the scaffold is made once, in the
scaffold's repository, then reaches each server when that server's pointer
moves. Nothing under `scaffold/` is edited from a server repository.

A tool reaches a server as a folder under `apps/` in the server repository:
a compose file, an example settings file and a Caddy snippet. An app's image
is built and published by the app's own repository, and the server pins it
by digest. A static site is not a container at all. The site builder, which
is itself one of the apps, builds it from its repository and Caddy serves
the result.

## What runs on every server

Every server runs Ubuntu, Docker and Caddy. Caddy is the only program that
publishes a port, and it holds the certificates for every site on the
server. Each tool runs in its own container, and most servers also run the
sign-in gateway, a small ntfy service for alerts and the deploy signal, and
the site builder when the server hosts static sites.

Four servers use the scaffold today: the RCH and MCH department servers,
markbot and Journal Watch. Journal Watch runs no scaffold gateway, because
its own application signs its readers in and also guards its project board.
The markbot server runs two gateways, one for each of the two domains it
serves, as the scaffold's [second-gateway design](how-a-request-is-answered.md)
allows.

## The parts in one picture

The diagram shows where each component sits. The repositories on the left
are where people make changes. The server on the right is what visitors
reach.

```mermaid
flowchart LR
  subgraph GitHub
    scaffold["Scaffold<br/>vps-base-template"]
    template["Server template<br/>server-instance-template"]
    serverrepo["Server repository<br/>apps, roles, encrypted settings"]
    gatewayrepo["Gateway<br/>vps-scaffold-auth"]
    apprepo["App made from<br/>vps-app-template + vps-app-kit"]
    siterepo["Site made from<br/>vps-static-site-template"]
    brands["Brand packs<br/>vps-site-brands"]
  end
  template -- "copied once" --> serverrepo
  scaffold -- "submodule pointer" --> serverrepo
  gatewayrepo -- "image pinned by digest" --> serverrepo
  apprepo -- "image pinned by digest" --> serverrepo
  brands --> apprepo
  brands --> siterepo
  subgraph Server
    caddy["Caddy"]
    gateway["Sign-in gateway"]
    app["App containers"]
    builder["Site builder"]
    files["Built sites"]
    editor["Content-editor broker"]
  end
  serverrepo -- "signed push, release tree" --> caddy
  visitor(("Visitor")) --> caddy
  caddy -- "may this person open this path?" --> gateway
  caddy --> app
  caddy --> files
  caddy --> editor
  siterepo -- "webhook on push" --> builder
  builder --> files
  editor -- "commit in the editor's name" --> siterepo
```

## How the tools are kept apart

The scaffold applies the same rules to every container, drawn from section 5
of the CIS Docker benchmark. Each container runs as an unprivileged user,
loses every Linux capability it does not need, cannot gain new privileges,
has a read-only root filesystem with named places it may write, and has
limits on memory and on the number of processes. A container is never
privileged and never sees the Docker socket. The server's CI checks the
declared compose files against these rules before a change is merged, and
the on-server audit checks the running containers again.

The scaffold also generates the networks. Each app gets one private network
that only it and Caddy share, so one app cannot reach another app's
backend, and cannot present itself to another app as Caddy. An app that has
its own database talks to it over a further private network that the app
defines. The compose audit fails if two apps ever share a network that Caddy
can reach.

## The generated Caddy bundle

Caddy's configuration is assembled, not written by hand. Each app's snippet
lives in its own folder, and the scaffold's renderer combines every snippet
into one bundle, adds the same defaults to every site (an access log that
removes tokens from addresses and records who made each request, a baseline
of security headers, the static-asset cache rule and the name of the
gateway that guards the site), and writes the network wiring
beside it. The renderer also writes the tables that the gateway reads: each
app's roles and the paths each role opens, and a table of who can reach each
site. The bundle is committed like a lock file. CI fails if the committed
bundle differs from what the renderer would produce, so a route on the
server is always one that a person has reviewed.

The renderer refuses a snippet whose access rules it cannot state exactly,
such as a guard that names an undeclared role, two handles whose paths
overlap with different rules, or a public path with no recorded reason.
[How a request is answered](how-a-request-is-answered.md) describes the
guards, and the [gateway's section](../gateway/who-can-reach-what.md)
describes how roles are given to people.
