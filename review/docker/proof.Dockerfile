# The proof image: the toolchains a proof needs, with no credential and no network at run time.
# Build:  docker build -f review/docker/proof.Dockerfile -t backbar-review-proof:1 review/docker
# The runner starts it with --network none, so a Go module or Python package that the repository
# does not vendor must be baked in here. Add the toolchains your repositories use.
FROM golang:1.25-bookworm
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-pytest make git \
 && rm -rf /var/lib/apt/lists/*
