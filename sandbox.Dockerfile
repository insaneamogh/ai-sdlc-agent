# The image tests run in when SANDBOX uses Docker. Build it with `make sandbox`.
FROM golang:1-bookworm AS go
FROM node:22-bookworm-slim AS node

FROM python:3.13-slim-bookworm
COPY --from=go /usr/local/go /usr/local/go
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm
ENV PATH=/usr/local/go/bin:/usr/local/bin:/usr/bin:/bin
