# The end-to-end rig's records app (deployd/e2e). SCHEMA picks the
# migrations the image runs (v1, v2a, v2b); RELEASE_ID is what X-Release
# reports, so the rig can tell builds apart.
FROM golang:1.27.5-alpine@sha256:116c17d8c68fa18fe4d06e6701246279c4640780f2b45d91282fa33b3bc8e3b1 AS build
ARG SCHEMA=v1
ARG RELEASE_ID=dev
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY . .
RUN CGO_ENABLED=0 go build -trimpath -ldflags "-s -w -X main.schema=${SCHEMA} -X github.com/uppertoe/vps-app-kit/release.ID=${RELEASE_ID}" -o /out/app . \
 && mkdir -p /out/data

FROM scratch
COPY --from=build /out/app /app
COPY --from=build --chown=65532:65532 /out/data /data
USER 65532:65532
EXPOSE 8080
ENTRYPOINT ["/app"]
