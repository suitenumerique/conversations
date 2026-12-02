#!/bin/sh
set -eu

bootstrap=$(mktemp)
trap 'rm -f "$bootstrap"' EXIT
curl --fail --silent --show-error --location \
  https://raw.githubusercontent.com/numerique-gouv/tools/refs/heads/main/kind/create_cluster.sh \
  --output "$bootstrap"
bash -s -- conversations < "$bootstrap"
