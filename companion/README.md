# Companion devices

A companion device is a small machine an adopter already owns, such as a
home server or a Raspberry Pi, that runs a job the servers should not run
themselves. Each folder here is one such job, installed with its own
`install.sh` and described in its own `README.md`.

- `renovate-updater/` runs Renovate as your GitHub App on a daily timer, in
  place of a hosted CI runner. It needs outbound HTTPS only.

This folder is a proposal and is not used by any server or role.
