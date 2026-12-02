#!/bin/sh
set -eu

bootstrap=$(mktemp)
trap 'rm -f "$bootstrap"' EXIT
curl --fail --silent --show-error --location \
  --proto '=https' --proto-redir '=https' \
  https://raw.githubusercontent.com/numerique-gouv/tools/refs/heads/main/kind/create_cluster.sh \
  --output "$bootstrap"
bash -s -- conversations < "$bootstrap"
