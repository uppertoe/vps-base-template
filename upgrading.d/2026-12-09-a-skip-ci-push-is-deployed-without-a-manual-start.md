## 2026-12-09 — A push marked [skip ci] is deployed without a manual start

Auto-apply: yes

`vps-deploy-poll.timer` runs every five minutes, with a random delay of up to
90 seconds, on a server that deploys from the release tree with automatic
deploys on. It asks the server repository, with one `ls-remote`, whether the
branch differs from the live release. When it does, the poll fetches the
commit, runs the signature gate (`vps-release check-commit`, the check
`prepare` applies) and starts `auto-deploy.service`, so a push marked
`[skip ci]`, which sends no deploy ping, no longer waits for the daily timer or
for someone to start the unit. It starts nothing while a deploy is running.
A commit the signature gate refuses sends one alert and is not checked again;
a commit whose deploy fails is not started again by the poll. A new commit is
judged afresh. The daily timer and the deploy ping are unchanged. No operator
action is needed (docs/16, "Knowing a deploy has finished").
