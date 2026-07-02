#!/bin/sh
set -e

# Substitute only the DB_* variables we control -- not $1/$2 SQL params
# (those are already gone after envsubst resolves the source block vars).
envsubst '${DB_HOST} ${DB_PORT} ${DB_NAME} ${DB_USER} ${DB_PASS}' \
  < /etc/toolbox/tools.yaml.template \
  > /etc/toolbox/tools.yaml

exec toolbox --tools-file /etc/toolbox/tools.yaml --port 5000 --address 0.0.0.0
