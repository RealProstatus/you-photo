#!/bin/sh
set -eu
umask 077

backup_dir=${1:?Pass a backup directory outside the repository}
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
mkdir -p "$backup_dir"
backup_dir=$(cd "$backup_dir" && pwd)
backup="$backup_dir/youphoto-$(date -u +%Y%m%dT%H%M%SZ).dump"
temporary=$(mktemp "$backup_dir/.youphoto-XXXXXX")
trap 'rm -f -- "$temporary"' EXIT HUP INT TERM

docker compose -f "$script_dir/../docker-compose.yml" exec -T db sh -ec \
    'pg_dump -U "$POSTGRES_USER" --format=custom "$POSTGRES_DB"' > "$temporary"
test -s "$temporary"
mv -- "$temporary" "$backup"
printf '%s\n' "$backup"
