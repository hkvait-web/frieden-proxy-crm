#!/usr/bin/env bash
set -euo pipefail

source_tree=$(realpath "$1")
probe=$(realpath "$2")
sha=cbefee184170e3e21df1d0bf20f430fa1622ad8b
test "$(git -C "$source_tree" rev-parse HEAD)" = "$sha"
test -z "$(git -C "$source_tree" status --porcelain)"
printf 'Checked out and building exact PR commit %s\n' "$sha"

prefix="erp-disposable-smoke-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
network="$prefix-net"
pg="$prefix-pg"
source_web="$prefix-source"
logical_web="$prefix-logical"
offsite_web="$prefix-offsite"
app_image="$prefix-app"
worker_image="$prefix-worker"
scratch=$(mktemp -d "$RUNNER_TEMP/erp-smoke.XXXXXX")
cleanup() {
    docker rm -f "$source_web" "$logical_web" "$offsite_web" "$pg" >/dev/null 2>&1 || true
    docker network rm "$network" >/dev/null 2>&1 || true
    rm -f -- "$scratch/logical.zip" "$scratch/physical.dump" "$scratch/encrypted.fpb" \
              "$scratch/unapproved-web.log" "$scratch/unapproved-migration.log" "$scratch/health.log"
    rmdir -- "$scratch"
}
trap cleanup EXIT

export POSTGRES_PASSWORD=$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')
export SECRET_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
export PILOT_OWNER_PASSWORD=$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')
export BACKUP_ENCRYPTION_KEY=$(python3 -c 'import base64,secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())')
export PILOT_OWNER_EMAIL=pilot-owner@example.test
for value in "$POSTGRES_PASSWORD" "$SECRET_KEY" "$PILOT_OWNER_PASSWORD" "$BACKUP_ENCRYPTION_KEY"; do
    printf '::add-mask::%s\n' "$value"
done
export BOOTSTRAP_OWNER_PASSWORD="$PILOT_OWNER_PASSWORD"

docker build --tag "$app_image" "$source_tree"
docker build --tag "$worker_image" "$source_tree/backup_worker"
docker network create --internal "$network" >/dev/null
docker run -d --name "$pg" --network "$network" --network-alias pg \
    -e POSTGRES_USER=pilot_smoke -e POSTGRES_PASSWORD -e POSTGRES_DB=pilot_source \
    postgres:18-bookworm >/dev/null
for attempt in $(seq 1 30); do
    if docker exec "$pg" pg_isready -h 127.0.0.1 -U pilot_smoke -d pilot_source >/dev/null 2>&1; then
        break
    fi
    sleep 1
done
docker exec "$pg" pg_isready -h 127.0.0.1 -U pilot_smoke -d pilot_source >/dev/null
for db in pilot_logical_recovery pilot_offsite_recovery; do
    docker exec "$pg" createdb -U pilot_smoke "$db"
done
printf 'PASS: private disposable PostgreSQL 18 is ready\n'

db_url() {
    printf 'postgresql://pilot_smoke:%s@pg:5432/%s?sslmode=disable' "$POSTGRES_PASSWORD" "$1"
}
source_url=$(db_url pilot_source)
logical_url=$(db_url pilot_logical_recovery)
offsite_url=$(db_url pilot_offsite_recovery)

common=(--network "$network" -e SECRET_KEY -e APP_ENV=production -e COOKIE_SECURE=true
        -e RAILWAY_ENVIRONMENT_ID=disposable-test -e "RAILWAY_GIT_COMMIT_SHA=$sha")
run_erp() {
    local url="$1"
    shift
    docker run --rm "${common[@]}" -e "DATABASE_URL=$url" -e "APP_APPROVED_RELEASE_SHA=$sha" "$app_image" "$@"
}
start_erp() {
    local name="$1" url="$2"
    docker run -d --name "$name" "${common[@]}" -e "DATABASE_URL=$url" \
        -e "APP_APPROVED_RELEASE_SHA=$sha" "$app_image" >/dev/null
}
probe_erp() {
    docker exec -i -e PILOT_OWNER_EMAIL -e PILOT_OWNER_PASSWORD "$1" python - "$2" < "$probe"
}
wait_health() {
    local name="$1" expected="$2"
    for attempt in $(seq 1 20); do
        if probe_erp "$name" "$expected" > "$scratch/health.log" 2>&1; then
            cat "$scratch/health.log"
            return
        fi
        sleep 1
    done
    cat "$scratch/health.log"
    docker logs --tail 25 "$name" 2>&1
    return 1
}

if timeout 30 docker run --rm "${common[@]}" -e "DATABASE_URL=$source_url" \
    "$app_image" > "$scratch/unapproved-web.log" 2>&1; then
    printf 'Unapproved managed Gunicorn startup was allowed\n' >&2
    exit 1
fi
grep -q 'Release blocked' "$scratch/unapproved-web.log"
printf 'PASS: unapproved Gunicorn startup was refused\n'

if docker run --rm "${common[@]}" -e "DATABASE_URL=$source_url" \
    "$app_image" flask --app app railway-release-db > "$scratch/unapproved-migration.log" 2>&1; then
    printf 'Unapproved migration was allowed\n' >&2
    exit 1
fi
grep -q 'Release blocked' "$scratch/unapproved-migration.log"
test "$(docker exec "$pg" psql -U pilot_smoke -d pilot_source -Atc \
    "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")" = 0
printf 'PASS: unapproved migration left the PostgreSQL source schema empty\n'

start_erp "$source_web" "$source_url"
wait_health "$source_web" 503
run_erp "$source_url" flask --app app railway-release-db
run_erp "$source_url" flask --app app railway-release-db
wait_health "$source_web" 200
docker run --rm "${common[@]}" -e "DATABASE_URL=$source_url" -e "APP_APPROVED_RELEASE_SHA=$sha" \
    -e BOOTSTRAP_OWNER_PASSWORD "$app_image" flask --app app provision-owner \
    --email "$PILOT_OWNER_EMAIL" --name "Disposable pilot owner"
unset BOOTSTRAP_OWNER_PASSWORD
probe_erp "$source_web" upload

docker exec -i "$source_web" python - <<'PY'
from app import app, db
from backup_utils import export_database

with app.app_context():
    manifest = export_database(db.engine, db.metadata, "/tmp/pilot-logical.zip")
    assert any(table["name"] == "document_record" and table["rows"] == 1 for table in manifest["tables"])
print("PASS: PostgreSQL logical backup includes the uploaded document")
PY
docker cp "$source_web:/tmp/pilot-logical.zip" "$scratch/logical.zip"
chmod 644 "$scratch/logical.zip"
docker run --rm "${common[@]}" -e "DATABASE_URL=$logical_url" -e "APP_APPROVED_RELEASE_SHA=$sha" \
    --mount "type=bind,source=$scratch/logical.zip,target=/tmp/backup.zip,readonly" "$app_image" \
    python restore_backup.py /tmp/backup.zip --restore-into-empty-target
start_erp "$logical_web" "$logical_url"
wait_health "$logical_web" 200
probe_erp "$logical_web" logical-restore

docker exec "$pg" pg_dump -U pilot_smoke -d pilot_source --format=custom \
    --no-owner --no-acl --compress=6 > "$scratch/physical.dump"
docker run --rm -i --network none -e BACKUP_ENCRYPTION_KEY "$worker_image" python -c '
import base64, os, shutil, sys, tempfile
from pathlib import Path
from backup_worker import encrypt_file

with tempfile.TemporaryDirectory() as temp:
    source = Path(temp) / "source.dump"
    archive = Path(temp) / "encrypted.fpb"
    with source.open("wb") as target:
        shutil.copyfileobj(sys.stdin.buffer, target)
    encrypt_file(source, archive, base64.urlsafe_b64decode(os.environ["BACKUP_ENCRYPTION_KEY"]))
    with archive.open("rb") as encrypted:
        shutil.copyfileobj(encrypted, sys.stdout.buffer)
' < "$scratch/physical.dump" > "$scratch/encrypted.fpb"
chmod 644 "$scratch/encrypted.fpb"
docker run --rm --network none -e BACKUP_ENCRYPTION_KEY \
    --mount "type=bind,source=$scratch/encrypted.fpb,target=/tmp/pilot.fpb,readonly" "$worker_image" \
    python restore_offsite_backup.py /tmp/pilot.fpb --verify-only
docker run --rm --network "$network" -e BACKUP_ENCRYPTION_KEY -e "DATABASE_URL=$offsite_url" \
    --mount "type=bind,source=$scratch/encrypted.fpb,target=/tmp/pilot.fpb,readonly" "$worker_image" \
    python restore_offsite_backup.py /tmp/pilot.fpb --restore-into-empty-target
start_erp "$offsite_web" "$offsite_url"
wait_health "$offsite_web" 200
probe_erp "$offsite_web" encrypted-postgres-restore
printf 'PASS: actual startup and both attachment recovery paths completed on disposable PostgreSQL\n'
