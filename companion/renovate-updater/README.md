# Renovate updater for a spare machine

The updater runs Renovate on a small machine you already own, such as a home
server or a Raspberry Pi, in place of a hosted CI runner. It needs only
outbound HTTPS: nothing on the machine is reachable from outside, and no
port is opened.

Renovate acts as your GitHub App. Each pass mints its own one-hour
installation token from the app's private key, so no long-lived token is
stored anywhere. The passes run one at a time in the pinned Renovate image,
under a hard memory limit, with a low CPU and disk priority. If the machine
runs short of memory, the kernel and earlyoom kill the Renovate container
first, before any of the machine's own services.

## What gets installed

- `/opt/renovate-updater/` holds the scripts, your global `config.js`, this
  README and a pinned, checksum-verified `gh` for the freshness check.
- `/etc/renovate-updater/updater.conf` holds the settings, none of them secret.
- `/etc/renovate-updater/secrets/` holds the secrets, one value per file,
  each owned by root with mode 0600.
- `renovate-updater.timer` runs every pass daily, at `UPDATER_SCHEDULE`.
- `renovate-freshness.timer` runs the weekly update-pipeline check, at
  `FRESHNESS_SCHEDULE`. That check opens an issue in a server repository
  when its pipeline has drifted.
- `renovate-updater-alert@.service` sends an ntfy message when either job
  fails.

The machine needs Docker, curl, jq and openssl, and about 2 GB of disk for
the image.

## Installing

1. Copy `updater.conf.example` into the repository that holds your
   `config.js`, then fill it in. Each pass is one line, and `PASSES` in the
   example shows a servers pass and a fleet pass.
2. On the machine, from a checkout of that repository, run:

   ```sh
   sudo ./install.sh --conf updater.conf --config-js config.js
   ```

   The timers are not enabled yet.
3. Fill the secrets (below).
4. Prove the setup with one dry run, then read the memory it used:

   ```sh
   sudo systemd-run --unit renovate-dryrun --wait --collect \
     -p OOMScoreAdjust=1000 -p Nice=19 -p RuntimeDirectory=renovate-updater \
     /opt/renovate-updater/bin/renovate-updater --dry-run
   sudo tail /var/lib/renovate-updater/peaks.log
   ```

5. If the peak sits well under `MEMORY_LIMIT`, and the machine has that much
   memory to spare at the scheduled hour, turn off the old runner's schedule,
   then enable the timers:

   ```sh
   sudo ./install.sh --conf updater.conf --config-js config.js --enable-timers
   ```

To change a setting, edit the file in the repository and run `install.sh`
again.

## Secrets

Each command below is run from your own computer. Each one copies a value
from a local file into the machine's secret file, so the value never appears
in a command line or a log. Replace `HOST` with the machine's SSH name.

- The GitHub App's private key, which GitHub lets you download from the
  app's settings page as a `.pem` file:

  ```sh
  ssh HOST 'sudo tee /etc/renovate-updater/secrets/app-key.pem >/dev/null' < app-private-key.pem
  ```

- The registry password, if `REGISTRY_HOST` is set (for GHCR, a classic
  token with `read:packages`):

  ```sh
  ssh HOST 'sudo tee /etc/renovate-updater/secrets/registry-token >/dev/null' < registry-token.txt
  ```

- The ntfy topic for failure alerts, and a token if your ntfy server needs
  one:

  ```sh
  ssh HOST 'sudo tee /etc/renovate-updater/secrets/ntfy-topic >/dev/null' < ntfy-topic.txt
  ```

The files keep their 0600 mode, because `tee` writes into the existing file.

## Memory

`MEMORY_LIMIT` is a hard limit with no swap. If a pass reaches it, Docker
kills only that container, the pass is marked failed and an alert is sent.
Every pass appends its exit code, whether it was killed and its peak memory
to `/var/lib/renovate-updater/peaks.log`. Set the limit about 25 per cent
above the largest peak you have seen, and keep `NODE_HEAP_MB` about 190 MiB
below it.

## Day to day

- `systemctl list-timers 'renovate-*'` shows the next runs.
- `journalctl -u renovate-updater` shows the last run's log.
- `sudo systemctl start renovate-updater` starts a run now.
- `sudo /opt/renovate-updater/bin/renovate-updater --only LABEL` runs one
  pass.

## Removing it

```sh
sudo systemctl disable --now renovate-updater.timer renovate-freshness.timer
sudo rm -f /etc/systemd/system/renovate-updater.* /etc/systemd/system/renovate-freshness.* \
  /etc/systemd/system/renovate-updater-alert@.service
sudo systemctl daemon-reload
sudo rm -rf /opt/renovate-updater /etc/renovate-updater /var/cache/renovate-updater /var/lib/renovate-updater
```
