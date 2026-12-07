## 2026-12-07 — Each container logs to files of its own

Auto-apply: no — run the site play by hand, because the Docker role changes the daemon's configuration and restarts dockerd (docs/12)

Docker's default log driver changes from journald to `local`: each container
writes at most three files of 5 MB, compressed when rotated, so one app's
flood can rotate out only its own lines (docs/08, "Container logs"). The log
export ships each container's lines in a folder of its own, saved by the new
`vps-container-logs`, which the deploy wrapper also runs before it recreates
containers. The site play restarts dockerd; live-restore keeps the containers
running through it.

A container keeps the driver it was created with, so each container moves to
the new driver the next time it is recreated, by an image update or a deploy
that changes it. Until then its lines reach the export through the journal,
as before. To move every container at once, arrange a quiet moment with the
person responsible for the server, because it restarts every app. Afterwards,
`sudo docker inspect -f '{{.HostConfig.LogConfig.Type}}' <container>` shows
`local`, `sudo docker logs <container>` shows the app's lines, and
`journalctl` no longer shows container output; read container logs with
`docker logs` from then on.
