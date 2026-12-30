#!/usr/bin/env bash
# Would a restore from a backup drive give Immich back? Try it, beside the real one:
#
#   sudo bash restore-rehearsal.sh /dev/disk/by-uuid/<UUID>     the drive, not mounted
#   sudo bash restore-rehearsal.sh --folder /path/um690-backup  a copy of its folder
#
# What it does, all of it thrown away at the end:
#  - a new PostgreSQL in a temporary folder, loaded as in RESTORE.md from the
#    newest database dump ON THE DRIVE;
#  - a second Immich, web API only (no background jobs), on 127.0.0.1:$PORT,
#    in a mount namespace of its own where the drive's immich/library,
#    immich/profile and archive, read-only, stand where Immich expects them
#    and the real folders cannot be seen;
#  - it asks that Immich for $SAMPLE random photos and compares what it
#    serves with the drive's SHA256SUMS, and counts the photos the restored
#    database knows whose file the drive does not have.
#
# A drive holds one person's photos: those in a folder the drive does not have
# at all (the other person's part of the library, the archive) are counted
# apart, as kept on other drives.
#
# The real Immich, its database, its Redis and its files are not touched, and
# nothing is written to the drive.
set -euo pipefail
SAMPLE=${SAMPLE:-200}
PORT=${PORT:-2284}
MAX_MISSING_PERCENT=${MAX_MISSING_PERCENT:-0.5}
MEDIA=/media/immich/data        # services.immich.mediaLocation
ARCHIVE=/media/immich/archive   # the external library's folder (server.nix)

die() { echo "$*" >&2; exit 2; }
[ "$(id -u)" = 0 ] || die "run as root"
[ $# -ge 1 ] || die "usage: sudo bash $0 /dev/disk/by-uuid/<UUID> | --folder /path/um690-backup"

exe() { systemctl cat "$1" | sed -n 's/^ExecStart=\([^ ]*\).*/\1/p' | head -n 1; }
PG=$(dirname "$(exe postgresql.service)")
IMMICH=$(exe immich-server.service)
REDIS=$(dirname "$(exe redis-immich.service)")
IMPATH=$(systemctl show immich-server.service -p Environment --value | tr ' ' '\n' | sed -n 's/^PATH=//p')
PRELOAD=$(cd / && runuser -u postgres -- "$PG/psql" -Atc 'show shared_preload_libraries')
for f in "$PG/initdb" "$IMMICH" "$REDIS/redis-server"; do [ -x "$f" ] || die "not found: $f"; done

R=$(mktemp -d /var/tmp/immich-rehearsal.XXXXXX)
chown immich: "$R"; chmod 700 "$R"
as() { (cd / && runuser -u immich -- "$@"); }
sql() { as "$PG/psql" -h "$R" -U postgres -d immich -X -At "$@"; }
cleanup() {
  set +e
  systemctl stop immich-restore-rehearsal.service 2>/dev/null
  [ -S "$R/redis.sock" ] && as "$REDIS/redis-cli" -s "$R/redis.sock" shutdown nosave >/dev/null 2>&1
  [ -f "$R/pgdata/postmaster.pid" ] && as "$PG/pg_ctl" -D "$R/pgdata" -m immediate -w stop >/dev/null 2>&1
  mountpoint -q "$R/drive" && umount "$R/drive"
  mountpoint -q "$R/drive" || rm -rf "$R"
}
trap cleanup EXIT

if [ "$1" = --folder ]; then
  B=${2:?folder}
else
  # No backup run while the drive is ours.
  mkdir -p /run/photo-backup; exec 9>/run/photo-backup/lock
  flock -n 9 || die "a backup run is going; try again when it is done"
  mkdir "$R/drive"
  ntfs-3g "$1" "$R/drive" -o "ro,noatime,uid=$(id -u immich),gid=$(id -g immich),umask=077" || die "could not mount $1"
  B=$R/drive/um690-backup
fi
[ -f "$B/SHA256SUMS" ] || die "$B has no SHA256SUMS: not a finished backup"

DUMP=$(find "$B/immich/db" -name 'immich-db-backup-*.sql.gz' -not -path '*/.history/*' | awk -F/ '{print $NF "\t" $0}' | sort | tail -n 1 | cut -f2)
[ -n "$DUMP" ] || die "no database dump under $B/immich/db"
echo "drive's folder:  $B ($(head -n 2 "$B/last-backup.txt" 2>/dev/null | tail -n 1))"
echo "database dump:   ${DUMP#"$B"/}"

echo "== a new, empty PostgreSQL, and the dump loaded into it as RESTORE.md says"
as "$PG/initdb" -D "$R/pgdata" -U postgres -E UTF8 --locale=C.UTF-8 -A trust >/dev/null
as "$PG/pg_ctl" -D "$R/pgdata" -w -l "$R/pg.log" \
  -o "-c listen_addresses='' -c unix_socket_directories='$R' -c shared_preload_libraries='$PRELOAD' -c fsync=off" start >/dev/null
as "$PG/createuser" -h "$R" -U postgres immich
as "$PG/createdb" -h "$R" -U postgres -O immich immich
gzip -dc "$DUMP" | as "$PG/psql" -h "$R" -U postgres -d immich -X -q -o /dev/null 2>"$R/load.err" || true
grep -E '^(psql:[^ ]*: )?(ERROR|FATAL|PANIC):' "$R/load.err" > "$R/load.errors" || true
# Dumps made before 2026-12-28 21:00 still name an extension that is gone.
expected=$(grep -c 'vectors' "$R/load.errors" || true)
other=$(grep -vc 'vectors' "$R/load.errors" || true)
echo "loaded: $(sql -c 'select count(*) from asset') assets, $(sql -c 'select count(*) from person') people, $(sql -c 'select count(*) from "user"') users; $expected errors about the old vectors extension, $other others"
[ "$other" = 0 ] || { grep -v vectors "$R/load.errors" | head -n 5; die "the dump did not load cleanly"; }

echo "== a second Immich on 127.0.0.1:$PORT over that database and the drive's files"
as "$REDIS/redis-server" --port 0 --unixsocket "$R/redis.sock" --unixsocketperm 700 --dir "$R" \
  --save '' --appendonly no --daemonize yes --pidfile "$R/redis.pid" --logfile "$R/redis.log" >/dev/null
mkdir -p "$R"/media/{library,upload,profile,backups,thumbs,encoded-video}
for d in upload backups thumbs encoded-video; do touch "$R/media/$d/.immich"; done
chown -R immich: "$R/media"
FOLDERS=(-p "BindReadOnlyPaths=$B/immich/library:$MEDIA/library"
         -p "BindReadOnlyPaths=$B/immich/profile:$MEDIA/profile")
if [ -d "$B/archive" ]; then FOLDERS+=(-p "BindReadOnlyPaths=$B/archive:$ARCHIVE"); fi
systemd-run --quiet --collect --unit=immich-restore-rehearsal \
  -p User=immich -p Group=immich -p PrivateMounts=yes \
  -p BindPaths="$R/media:$MEDIA" "${FOLDERS[@]}" \
  -p "Environment=PATH=$IMPATH" \
  -E "DB_URL=postgresql:///immich?host=$R&port=5432" -E "REDIS_SOCKET=$R/redis.sock" \
  -E IMMICH_HOST=127.0.0.1 -E "IMMICH_PORT=$PORT" -E "IMMICH_MEDIA_LOCATION=$MEDIA" \
  -E IMMICH_WORKERS_INCLUDE=api -E IMMICH_IGNORE_MOUNT_CHECK_ERRORS=true \
  -E IMMICH_MACHINE_LEARNING_URL=http://127.0.0.1:9 \
  "$IMMICH"
up=
for _ in $(seq 180); do
  if curl -fsS "http://127.0.0.1:$PORT/api/server/ping" 2>/dev/null | grep -q pong; then up=1; break; fi
  systemctl is-active --quiet immich-restore-rehearsal.service || break
  sleep 1
done
[ -n "$up" ] || { journalctl -u immich-restore-rehearsal.service -n 30 --no-pager | cut -c1-220; die "the second Immich did not come up"; }
echo "it answers: $(curl -fsS "http://127.0.0.1:$PORT/api/server/version")"

# A session for each user, written straight into the throwaway database
# (Immich keeps the SHA-256 of a session's token).
sql -F $'\t' -c 'select id, email from "user" where "deletedAt" is null' > "$R/users.tsv"
: > "$R/tokens.tsv"
while IFS=$'\t' read -r uid _; do
  token=$(head -c 24 /dev/urandom | base64 | tr -d '/+=')
  sql -q -c "insert into session (token, \"userId\", \"deviceType\", \"deviceOS\") values (sha256('$token'::bytea), '$uid', 'rehearsal', 'rehearsal')"
  printf '%s\t%s\n' "$uid" "$token" >> "$R/tokens.tsv"
done < "$R/users.tsv"
sql -F $'\t' -c 'select id, "ownerId", "originalPath" from asset where "deletedAt" is null and not "isOffline"' > "$R/assets.tsv"

echo "== what the second Immich serves, against the drive's SHA256SUMS"
python3 - "$R" "$B" "$PORT" "$SAMPLE" "$MAX_MISSING_PERCENT" "$MEDIA" "$ARCHIVE" <<'PY'
import hashlib, json, os, random, sys, urllib.request
work, base, port, sample, max_missing, media, archive = sys.argv[1:8]
sample, max_missing = int(sample), float(max_missing)

def unescape(name):   # sha256sum's escaping of names with a backslash or a newline
    return name.replace("\\n", "\n").replace("\\\\", "\\")

sums = {}
with open(f"{base}/SHA256SUMS", encoding="utf-8", newline="\n") as f:
    for line in f.read().split("\n"):
        if not line:
            continue
        escaped = line.startswith("\\")
        digest, name = line.lstrip("\\").split("  ", 1)
        sums[unescape(name) if escaped else name] = digest
tokens = dict(line.rstrip("\n").split("\t") for line in open(f"{work}/tokens.tsv"))
prefixes = [(media + "/library/", "immich/library/"), (media + "/upload/", "immich/upload/"),
            (archive + "/", "archive/")]


def this_drives(key):
    """Is KEY in a folder this drive has? The archive and each person's part of the library
    are on that person's drives only."""
    parts = key.split("/")
    top = parts[:3] if parts[:2] == ["immich", "library"] else parts[:1]
    return os.path.isdir(os.path.join(base, *top))


held, lacking, regenerated, elsewhere = [], [], 0, 0
for line in open(f"{work}/assets.tsv", encoding="utf-8"):
    asset, owner, path = line.rstrip("\n").split("\t", 2)
    if path.startswith(media + "/encoded-video/"):
        regenerated += 1   # the video half of a live photo: Immich writes it again from the photo
        continue
    key = next((new + path[len(old):] for old, new in prefixes if path.startswith(old)), None)
    if key is not None and key not in sums and not this_drives(key):
        elsewhere += 1
        continue
    (held if key in sums else lacking).append((asset, owner, path, key))
total = len(held) + len(lacking)
print(f"the restored database knows {total + elsewhere:,} photos and videos; {elsewhere:,} are "
      f"kept on other drives; of the other {total:,} this drive has the file of {len(held):,} and "
      f"lacks {len(lacking):,}; {regenerated:,} live-photo videos Immich makes again")
for _, _, path, _ in lacking[:10]:
    print(f"  not on the drive: {path}")

random.seed(0)
picked = random.sample(held, min(sample, len(held)))
good, bad = 0, []
for asset, owner, path, key in picked:
    request = urllib.request.Request(f"http://127.0.0.1:{port}/api/assets/{asset}/original",
                                     headers={"Authorization": f"Bearer {tokens[owner]}"})
    try:
        digest = hashlib.sha256()
        with urllib.request.urlopen(request, timeout=600) as answer:
            for block in iter(lambda: answer.read(1 << 20), b""):
                digest.update(block)
        if digest.hexdigest() == sums[key]:
            good += 1
        else:
            bad.append(f"{path}: other contents than SHA256SUMS says")
    except Exception as e:
        bad.append(f"{path}: {e}")
print(f"asked for {len(picked):,} at random: {good:,} came back with the right contents, {len(bad):,} did not")
for line in bad[:10]:
    print(f"  {line}")
with urllib.request.urlopen(urllib.request.Request(
        f"http://127.0.0.1:{port}/api/server/statistics",
        headers={"Authorization": f"Bearer {next(iter(tokens.values()))}"}), timeout=120) as answer:
    stats = json.load(answer)
print(f"its own count: {stats['photos']:,} photos, {stats['videos']:,} videos, "
      f"{len(stats['usageByUser'])} users")
ok = picked and not bad and (not total or 100 * len(lacking) / total <= max_missing)
print("REHEARSAL PASSED" if ok else "REHEARSAL FAILED")
sys.exit(0 if ok else 1)
PY
