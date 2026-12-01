#!/usr/bin/env bash
#
# Run one command against a Postgres that exists only for that command.
#
#   bash scripts/landing/with-postgres.sh dotnet test --filter "Category=Database"
#
# Starts a throwaway container on a free local port, waits until it accepts connections, exports the
# connection for the command, and removes the container when the command ends -- however it ends.
# The command never sees a development or live database: a test that drops a schema can only drop this one.
#
# What the command gets:
#   TEST_POSTGRES_CONNECTION   an ADO.NET connection string (Npgsql)
#   TEST_POSTGRES_URL          the same server as a postgres:// URL
#   PGHOST PGPORT PGUSER PGPASSWORD PGDATABASE
#
# Settings: WITH_POSTGRES_IMAGE (default postgres:16), WITH_POSTGRES_WAIT (seconds, default 60).

set -uo pipefail

[[ $# -gt 0 ]] || { echo "[with-postgres] usage: with-postgres.sh <command> [args...]" >&2; exit 2; }
command -v docker >/dev/null || { echo "[with-postgres] docker is not installed, so the database tests were NOT run" >&2; exit 2; }

IMAGE="${WITH_POSTGRES_IMAGE:-postgres:16}"
WAIT="${WITH_POSTGRES_WAIT:-60}"
NAME="gates-pg-$$-$RANDOM"
PASSWORD="gates-$RANDOM$RANDOM"

cleanup() { docker rm -f -v "$NAME" >/dev/null 2>&1; }
trap cleanup EXIT

# -P 127.0.0.1::5432 lets docker pick a free port, so two trains (or two gates) never collide.
docker run -d --name "$NAME" -e POSTGRES_PASSWORD="$PASSWORD" -e POSTGRES_DB=test -p 127.0.0.1::5432 "$IMAGE" >/dev/null ||
  { echo "[with-postgres] could not start $IMAGE, so the database tests were NOT run" >&2; exit 2; }
PORT="$(docker port "$NAME" 5432/tcp | head -1 | sed 's/.*://')"
[[ "$PORT" =~ ^[0-9]+$ ]] || { echo "[with-postgres] could not read the container's port" >&2; exit 2; }

deadline=$(( SECONDS + WAIT ))
# Twice in a row: the image's first start runs its init scripts on a temporary server, which answers and then stops.
ready=0
while (( SECONDS < deadline )); do
  if docker exec "$NAME" pg_isready -q -U postgres -d test -h 127.0.0.1 2>/dev/null; then
    ready=$(( ready + 1 ))
    [[ "$ready" -ge 2 ]] && break
  else
    ready=0
  fi
  sleep 1
done
[[ "$ready" -ge 2 ]] || { echo "[with-postgres] $IMAGE did not accept connections within ${WAIT}s, so the database tests were NOT run" >&2; exit 2; }

export PGHOST=127.0.0.1 PGPORT="$PORT" PGUSER=postgres PGPASSWORD="$PASSWORD" PGDATABASE=test
export TEST_POSTGRES_CONNECTION="Host=127.0.0.1;Port=$PORT;Username=postgres;Password=$PASSWORD;Database=test"
export TEST_POSTGRES_URL="postgres://postgres:$PASSWORD@127.0.0.1:$PORT/test"

"$@"
