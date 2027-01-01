#!/bin/sh
# The postgres entrypoint may source this file. Keep flags and reader credentials local.
(
  set -eu
  for dataset in demo_a demo_b; do
    if [ "$dataset" = demo_a ]; then
      READER_PASSWORD="${DEMO_A_READER_PASSWORD:?missing reader password}"
      offset=0
    else
      READER_PASSWORD="${DEMO_B_READER_PASSWORD:?missing reader password}"
      offset=7
    fi
    export READER_PASSWORD
    psql -X --single-transaction -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
      -v source="$dataset" -v reader="${dataset}_reader" -v shift="$offset" -f /seed/schema.sql
  done
)
