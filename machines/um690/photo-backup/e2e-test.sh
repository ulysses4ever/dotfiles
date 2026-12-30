#!/usr/bin/env bash
# The whole job against a real NTFS file system on a scratch disk image:
#
#   sudo bash e2e-test.sh /path/to/bin/photo-backup
#
# Everything lives in a temporary folder that is removed at the end; the real
# drives, /var/lib/photo-backup and /run/photo-backup are not touched.
set -u
PROGRAM=${1:?usage: sudo bash e2e-test.sh /path/to/bin/photo-backup}
[ "$(id -u)" = 0 ] || { echo "run as root"; exit 2; }
# The tools the program itself uses, the same ntfs-3g among them.
PATH="$(grep -o '^export PATH="[^$]*' "$PROGRAM" | cut -d'"' -f2)$PATH"

T=$(mktemp -d /tmp/photo-backup-e2e.XXXXXX)
LOOP=
LOOP2=
pass=0
fail=0
ok() { pass=$((pass + 1)); echo "PASS  $1"; }
bad() {
  fail=$((fail + 1)); echo "FAIL  $1"
  sed 's/^/      out| /' "$T/out" 2>/dev/null | tail -n 12
  sed 's/^/      err| /' "$T/err" 2>/dev/null | tail -n 12
  if grep -q "^$LOOP $D " /proc/mounts; then (cd "$D" && find . -not -path './Movies*' | sort | sed 's/^/      drive| /' | head -n 60); fi
}
check() { local what=$1; shift; if "$@"; then ok "$what"; else bad "$what"; fi; }
no() { ! "$@"; }

cleanup() {
  grep " $T/" /proc/mounts | cut -d' ' -f2 | while read -r m; do umount "$m"; done
  [ -n "$LOOP" ] && losetup -d "$LOOP"
  [ -n "$LOOP2" ] && losetup -d "$LOOP2"
  rm -rf "$T"
}
trap cleanup EXIT

truncate -s 500M "$T/disk.img"
LOOP=$(losetup --find --show "$T/disk.img")
mkntfs -Q -F -L e2e "$LOOP" >/dev/null || { echo "mkntfs failed"; exit 2; }
udevadm trigger --action=change "$LOOP"; udevadm settle
UUID=$(blkid -s UUID -o value "$LOOP")
for _ in $(seq 50); do [ -e "/dev/disk/by-uuid/$UUID" ] && break; sleep 0.1; done
[ -e "/dev/disk/by-uuid/$UUID" ] || { echo "no /dev/disk/by-uuid/$UUID"; exit 2; }

SRC=$T/src/archive
D=$T/check          # where this script looks at the image itself
B=$D/um690-backup
mkdir -p "$D"
look() { ntfs-3g "$LOOP" "$D" -o "${1:-ro},umask=077" || exit 2; }
unlook() { umount "$D" || exit 2; }
mounted() { grep -q "^$LOOP " /proc/mounts; }

config() { # margin
  cat > "$T/config.json" <<JSON
{"sections": [
   {"name": "archive", "source": "$SRC"},
   {"name": "immich/db/nightly", "source": "$T/src/backups", "require": [".immich"]}],
 "encrypted": [{"name": "papers", "source": "$T/src/papers", "password_file": "$T/password", "require": [".mark"]}],
 "drives": {"e2e": "$UUID"},
 "state_dir": "$T/state", "mount_root": "$T/run", "notify_user": null, "space_margin": $1,
 "guide": "$T/guide.md",
 "db": {"dump_command": ["sh", "-c", "echo 'SELECT 1;'"], "version_command": ["echo", "15.20"],
        "immich_version_url": null, "nightly_dir": "$T/src/backups"}}
JSON
}
config 20000000
echo "# How to restore" > "$T/guide.md"
export PHOTO_BACKUP_CONFIG=$T/config.json
# A second apart: dumps and history folders are named to the second.
pb() { sleep 1.1; "$PROGRAM" "$@" >"$T/out" 2>"$T/err"; }
listed_is_held() { [ "$(wc -l < "$B/SHA256SUMS")" -eq "$(find "$B/archive" "$B/immich" "$B/papers" -type f | wc -l)" ]; }
echo "correct horse" > "$T/password"
# What the drive's encrypted copy gives back, with the password in file $1.
papers() { rm -rf "$T/papers"; restic --no-cache --no-lock -q -r "$B/papers" -p "$1" restore latest --target "$T/papers" >/dev/null 2>&1; }
papers_match() { papers "$T/password" && diff -r "$T/src/papers" "$T/papers/papers"; }
dumps_unpack() {
  local n=0 f
  for f in "$B"/immich/db/fresh/immich-db-backup-*-v3.4.3-pg15.20.sql.gz; do
    [ "$(gzip -dc "$f")" = "SELECT 1;" ] || return 1
    n=$((n + 1))
  done
  [ $n -ge 1 ] && [ $n -le 3 ]
}
state() { python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$T/state/e2e.json" "$1"; }

python3 - "$T/src" <<'PY'
import os, sys
from pathlib import Path
src = Path(sys.argv[1]); a = src / "archive"
def w(rel, data):
    p = a / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(data)
w("2012/Изображения/Снимок экрана от 2012-07-18 19:20:21.png", b"screenshot")
w('odd/a?b*c<d>e|f".jpg', b"odd")
w("odd/trailing dot.", b"dot")
w("odd/Case.jpg", b"upper"); w("odd/case.jpg", b"lower")
w("2020/keep.jpg", os.urandom(300_000))
w("2020/change.jpg", b"before the change")
w("2020/delete.jpg", b"to be deleted")
w("2020/adopted.jpg", os.urandom(200_000))
w("2020/twin.jpg", b"A" * 5000)
w("big/five.bin", os.urandom(5_000_000))
(src / "outside").mkdir(); (src / "outside" / "shot.png").write_bytes(b"shot")
os.symlink(src / "outside", a / "screens")              # leaves the tree: copied as files
os.symlink("../2020/keep.jpg", a / "odd" / "rel-link")  # stays inside: copied as a link
os.symlink("/nonexistent/girls", a / "dangling")        # points nowhere: skipped
p = src / "papers"; (p / "Сканы").mkdir(parents=True); (p / ".mark").write_bytes(b"")
(p / "secret-list.txt").write_bytes(b"hunter2" * 50)
(p / "Сканы" / ("д" * 120 + ".pdf")).write_bytes(os.urandom(400_000))  # a name of 244 bytes
b = src / "backups"; b.mkdir(); (b / ".immich").write_bytes(b"")
(b / "immich-db-backup-20261226T020000-v3.4.3-pg15.20.sql.gz").write_bytes(b"nightly")
PY

# What the drive held before: one photo the server also has, one with a server
# file's name and size but other contents, and things only the drive has.
look rw
mkdir -p "$D/Old/Photos/sub" "$D/Movies"
cp "$SRC/2020/adopted.jpg" "$D/Old/Photos/sub/adopted.jpg"
python3 -c 'import sys; open(sys.argv[1], "wb").write(b"B" * 5000)' "$D/Old/Photos/twin.jpg"
echo "only here" > "$D/Old/Photos/only-on-drive.jpg"
head -c 1000000 /dev/urandom > "$D/Movies/film.mkv"
cp "$D/Movies/film.mkv" "$T/film.mkv"
unlook

echo "== a drive that was never taken over is refused"
pb run e2e; code=$?
check "run without .initialized fails" [ $code -eq 1 ]
check "  and says why" grep -q '\.initialized' "$T/err"
check "  and leaves the drive unmounted" no mounted
check "  and makes no database dump for it" [ ! -e "$T/state/fresh" ]
look; check "  and writes nothing" [ ! -e "$B" ]; unlook

echo "== taking over what the drive already holds"
pb adopt e2e --section archive --from Old/Photos; code=$?
check "adopt without --go succeeds" [ $code -eq 0 ]
check "  reports the one identical file" grep -q '1 file (200 kB) with the same contents.*would be moved' "$T/out"
check "  lists the look-alike as different" grep -q 'Old/Photos/twin.jpg' "$T/out"
check "  says what would stay behind" grep -q 'Old/Photos would still hold 2 files .*; 1 of them (10 B) has no file of that name and size' "$T/out"
check "  refuses a --from that leaves the drive" sh -c "! '$PROGRAM' adopt e2e --section archive --from ../src --go 2>/dev/null"
look
check "  changes nothing" [ -f "$D/Old/Photos/sub/adopted.jpg" -a ! -e "$B" ]
unlook
pb adopt e2e --section archive --from Old/Photos --go; code=$?
check "adopt --go succeeds" [ $code -eq 0 ]
check "  leaves the drive unmounted" no mounted
look
check "  moved the identical file into place" cmp -s "$SRC/2020/adopted.jpg" "$B/archive/2020/adopted.jpg"
check "  gave it the server's time" [ "$(stat -c %Y "$SRC/2020/adopted.jpg")" = "$(stat -c %Y "$B/archive/2020/adopted.jpg")" ]
check "  removed the folder it emptied" [ ! -e "$D/Old/Photos/sub" ]
check "  left the look-alike and the drive-only file" [ -f "$D/Old/Photos/twin.jpg" -a -f "$D/Old/Photos/only-on-drive.jpg" ]
check "  wrote the move down on the drive, old place and new" grep -qP '\tarchive\tOld/Photos/sub/adopted.jpg\t2020/adopted.jpg\t\d+$' "$B/adopted.tsv"
check "  and on the server" cmp -s "$B/adopted.tsv" "$T/state/e2e.adopted.tsv"
check "  did not yet mark the drive ready" [ ! -e "$B/.initialized" ]
unlook
check "  said what stays behind" grep -q 'Old/Photos still holds 2 files .*; 1 of them (10 B) has no file of that name and size' "$T/out"
check "  listed those files on the server" grep -qP '^only here\tOld/Photos/only-on-drive.jpg$' "$T/state/e2e.stayed-behind.txt"
pb run e2e; code=$?
check "a run is still refused" [ $code -eq 1 ]
pb adopt e2e --go; code=$?
check "adopt --go alone succeeds" [ $code -eq 0 ]
look; check "  and marks the drive ready" [ -f "$B/.initialized" ]; unlook

echo "== first run"
pb run e2e; code=$?
check "first run succeeds" [ $code -eq 0 ]
check "  copies 11 files, replaces none (the adopted one is kept)" grep -q '^archive: 11 files to copy, 0 to replace, 0 to remove' "$T/err"
check "  reads every file back" grep -q 'reading back every file' "$T/err"
check "  says it is safe to unplug" grep -q 'Safe to unplug' "$T/out"
check "  leaves the drive unmounted" no mounted
check "  records success" [ "$(state result)" = ok ]
look
check "  sha256sum accepts every file" sh -c "cd '$B' && sha256sum --check --quiet --strict SHA256SUMS"
check "  SHA256SUMS lists exactly the files held" listed_is_held
check "  Cyrillic and colons arrive" cmp -s "$SRC/2012/Изображения/Снимок экрана от 2012-07-18 19:20:21.png" "$B/archive/2012/Изображения/Снимок экрана от 2012-07-18 19:20:21.png"
check '  ?*<>|" arrive' cmp -s "$SRC/odd/a?b*c<d>e|f\".jpg" "$B/archive/odd/a?b*c<d>e|f\".jpg"
check "  a trailing dot arrives" cmp -s "$SRC/odd/trailing dot." "$B/archive/odd/trailing dot."
check "  names differing in case stay two files" [ "$(cat "$B/archive/odd/Case.jpg")$(cat "$B/archive/odd/case.jpg")" = upperlower ]
check "  a link out of the tree is copied as files" [ ! -L "$B/archive/screens" -a "$(cat "$B/archive/screens/shot.png")" = shot ]
check "  a link inside the tree stays a link" [ -L "$B/archive/odd/rel-link" ]
check "  a link to nowhere is skipped" [ ! -e "$B/archive/dangling" -a ! -L "$B/archive/dangling" ]
check "  the fresh dumps are there and unpack" dumps_unpack
check "  the nightly dumps are there" [ -f "$B/immich/db/nightly/immich-db-backup-20261226T020000-v3.4.3-pg15.20.sql.gz" ]
check "  last-backup.txt is written, the in-progress mark is gone" [ -f "$B/last-backup.txt" -a ! -e "$B/.run-in-progress" ]
check "  the list of checksums is on the drive too" cmp -s "$T/state/manifest.tsv" "$B/manifest.tsv"
check "  the restore guide is on the drive" cmp -s "$T/guide.md" "$B/HOW-TO-RESTORE.md"
check "  a disk that reports no health figures is no problem" no grep -qi 'wearing out' "$T/out" "$T/err"
unlook
pb status
check "status names the drive" grep -q '^e2e .*last backup today' "$T/out"

echo "== second run"
pb run e2e; code=$?
check "second run succeeds and copies no photo" [ $code -eq 0 -a "$(grep -c '^archive: 0 files to copy, 0 to replace, 0 to remove' "$T/err")" = 1 ]
check "  reads back only what it copied" grep -q 'reading back 1 copied file' "$T/err"

echo "== a changed and a deleted file"
echo "after the change, and longer" > "$SRC/2020/change.jpg"
rm "$SRC/2020/delete.jpg"
pb run e2e; code=$?
check "run succeeds" [ $code -eq 0 ]
look
check "  the old version is in .history" [ "$(cat "$B"/.history/*/archive/2020/change.jpg)" = "before the change" ]
check "  the deleted file is in .history" [ "$(cat "$B"/.history/*/archive/2020/delete.jpg)" = "to be deleted" ]
check "  the mirror has the new state" [ "$(cat "$B/archive/2020/change.jpg")" = "after the change, and longer" -a ! -e "$B/archive/2020/delete.jpg" ]
check "  sha256sum accepts every file" sh -c "cd '$B' && sha256sum --check --quiet --strict SHA256SUMS"
unlook

echo "== an edit that keeps the size and falls in the same second (rsync alone passes it by)"
python3 - "$SRC/2020/twin.jpg" <<'PY'
import os, sys
p = sys.argv[1]; st = os.stat(p)
open(p, "wb").write(b"C" * st.st_size)
os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns - st.st_mtime_ns % 1_000_000_000 + 500_000_000))
PY
pb run e2e; code=$?
check "run succeeds" [ $code -eq 0 ]
check "  rsync saw no change in the photos" grep -q '^archive: 0 files to copy, 0 to replace, 0 to remove' "$T/err"
look
check "  the new version is on the drive all the same" cmp -s "$SRC/2020/twin.jpg" "$B/archive/2020/twin.jpg"
check "  the old version is in .history" [ "$(head -c 3 "$B"/.history/*/superseded/archive/2020/twin.jpg)" = AAA ]
check "  sha256sum accepts every file" sh -c "cd '$B' && sha256sum --check --quiet --strict SHA256SUMS"
check "  SHA256SUMS lists exactly the files held" listed_is_held
check "  only three fresh dumps are kept" dumps_unpack
check "  the older ones are in .history" [ -n "$(ls "$B"/.history/*/immich/db/fresh/ 2>/dev/null)" ]
unlook

echo "== a nightly dump that the server no longer has"
mv "$T/src/backups/immich-db-backup-20261226T020000-v3.4.3-pg15.20.sql.gz" "$T/nightly.gz"
echo newer > "$T/src/backups/immich-db-backup-20261227T020000-v3.4.3-pg15.20.sql.gz"
pb run e2e; code=$?
check "run succeeds" [ $code -eq 0 ]
look
check "  the drive keeps it in .history" cmp -s "$T/nightly.gz" "$(echo "$B"/.history/*/immich/db/nightly/immich-db-backup-20261226T020000-v3.4.3-pg15.20.sql.gz)"
check "  and has the new one" [ -f "$B/immich/db/nightly/immich-db-backup-20261227T020000-v3.4.3-pg15.20.sql.gz" ]
unlook

echo "== a database dump that fails"
sed -i "s|echo 'SELECT 1;'|exit 3|" "$T/config.json"
look; before=$(ls "$B/immich/db/fresh"); unlook
echo "photo taken meanwhile" > "$SRC/2020/meanwhile.jpg"
pb run e2e; code=$?
check "run fails" [ $code -eq 1 ]
check "  and says the dump failed" grep -q 'database dump failed' "$T/err"
look
check "  the photos were copied all the same" [ "$(cat "$B/archive/2020/meanwhile.jpg")" = "photo taken meanwhile" ]
check "  the dumps on the drive are as before" [ "$(ls "$B/immich/db/fresh")" = "$before" ]
unlook
config 20000000

echo "== many files gone from the server at once"
mkdir "$SRC/many"; for i in $(seq 1100); do echo $i > "$SRC/many/$i.txt"; done
pb run e2e; code=$?
check "run with 1,100 new files succeeds" [ $code -eq 0 ]
rm -r "$SRC/many"
pb run e2e; code=$?
check "the run that would remove them is refused" [ $code -eq 1 ]
check "  and names the section to force" grep -q 'archive: would delete 1,100 .*--force archive' "$T/err"
look; check "  and removes nothing" [ "$(ls "$B/archive/many" | wc -l)" = 1100 ]; unlook
pb run e2e --force immich/db/nightly; code=$?
check "forcing another section does not help" [ $code -eq 1 ]
pb run e2e --force archive; code=$?
check "forcing that section does" [ $code -eq 0 ]
look
check "  the files are in .history" [ "$(ls "$B"/.history/*/archive/many | wc -l)" = 1100 ]
check "  and gone from the mirror" [ ! -e "$B/archive/many" ]
unlook

echo "== a copy that went bad on the drive, found after a cut-off run"
look rw
python3 - "$B/archive/2020/keep.jpg" <<'PY'
import os, sys
p = sys.argv[1]; st = os.stat(p)
with open(p, "r+b") as f:
    f.seek(1000); b = f.read(1); f.seek(1000); f.write(bytes([b[0] ^ 0xFF]))
os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
PY
echo "cut off" > "$B/.run-in-progress"
unlook
pb run e2e; code=$?
check "run succeeds" [ $code -eq 0 ]
check "  says the last run was cut off" grep -q 'cut off' "$T/out"
check "  says the drive's other files were not checked" grep -q 'other files on the drive were not checked' "$T/out"
check "  says a damaged copy was replaced" grep -q '1 damaged copy replaced: archive/2020/keep.jpg' "$T/out"
look
check "  the copy is good again" cmp -s "$SRC/2020/keep.jpg" "$B/archive/2020/keep.jpg"
check "  the bad copy was kept aside" [ -f "$(echo "$B"/.history/*/damaged/archive/2020/keep.jpg)" ]
check "  the in-progress mark is gone" [ ! -e "$B/.run-in-progress" ]
unlook

interrupt() { # signal: start a run and send it the signal once it has begun to copy
  "$PROGRAM" run e2e >"$T/out" 2>"$T/err" &
  local pid=$!
  for _ in $(seq 3000); do
    [ -e "$T/run/e2e/um690-backup/.run-in-progress" ] && break
    kill -0 $pid 2>/dev/null || break
    sleep 0.01
  done
  kill "-$1" $pid 2>/dev/null
  wait $pid; code=$?
  while pgrep -f "rsync .*$SRC/" >/dev/null; do sleep 0.2; done
}

echo "== a run that is stopped (SIGTERM, as systemctl stop and shutdown do)"
head -c 150000000 /dev/urandom > "$SRC/big/slow.bin"
interrupt TERM
check "the stopped run fails" [ $code -ne 0 ]
check "  and unmounts the drive" no mounted
check "  and records the failure" [ "$(state result)" = failed ]
look; check "  and leaves the in-progress mark" [ -e "$B/.run-in-progress" ]; unlook
pb run e2e; code=$?
check "the next run succeeds" [ $code -eq 0 ]
check "  and reads every file again" grep -q 'reading back every file' "$T/err"
look; check "  and the big file is whole" cmp -s "$SRC/big/slow.bin" "$B/archive/big/slow.bin"; unlook

echo "== a run that is killed outright (SIGKILL, as a crash)"
head -c 150000000 /dev/urandom > "$SRC/big/slow2.bin"
interrupt KILL
check "the killed run leaves the drive mounted" mounted
pb run e2e; code=$?
check "the next run takes the stale mount over and succeeds" [ $code -eq 0 ]
check "  and reads every file again" grep -q 'reading back every file' "$T/err"
check "  and unmounts the drive" no mounted
look; check "  and the big file is whole" cmp -s "$SRC/big/slow2.bin" "$B/archive/big/slow2.bin"; unlook

echo "== the encrypted folder"
look
check "the drive's copy opens with the password and is complete" papers_match
echo "wrong" > "$T/wrong"
check "  and not with another" no papers "$T/wrong"
check "  no name or content of it is readable on the drive" [ -z "$(find "$B/papers" | grep -E 'secret|Сканы'; grep -rl hunter2 "$B")" ]
unlook
echo "changed" > "$T/src/papers/secret-list.txt"; mv "$T/password" "$T/password.away"
pb run e2e; code=$?
check "without its password the run reports failure" [ $code -eq 1 ]
check "  and names the encrypted folder" grep -q 'papers: no encryption password' "$T/err"
mv "$T/password.away" "$T/password"
look; check "  and the drive keeps the copy it had" papers "$T/password"; unlook
pb run e2e; code=$?
check "with it again the run succeeds" [ $code -eq 0 ]
look; check "  and the drive's copy has the change" papers_match; unlook

echo "== more than the drive can hold"
truncate -s 600M "$SRC/big/huge.bin"
pb run e2e; code=$?
check "run is refused before copying" [ $code -eq 1 ]
check "  and says how much is free" grep -q 'free and this run needs' "$T/err"
check "  and unmounts the drive" no mounted
look; check "  and leaves no mark and no file" [ ! -e "$B/.run-in-progress" -a -z "$(ls -A "$B/archive/big" | grep huge)" ]; unlook
config -1000000000000   # no free-space check: let the copy itself run out of room
pb run e2e; code=$?
check "run fails when the copy runs out of room" [ $code -eq 1 ]
check "  and says so" grep -qi 'no space left' "$T/err"
check "  and unmounts the drive" no mounted
look
check "  and leaves no partial file" [ -z "$(ls -A "$B/archive/big" | grep huge)" ]
check "  and leaves the in-progress mark" [ -e "$B/.run-in-progress" ]
unlook
config 20000000
rm "$SRC/big/huge.bin"
pb run e2e; code=$?
check "the run after freeing space succeeds" [ $code -eq 0 ]
check "  and reads every file again" grep -q 'reading back every file' "$T/err"

echo "== what becomes another drive's"
python3 - "$T/config.json" <<'PY'
import json, sys
c = json.load(open(sys.argv[1]))
c["drives"]["other"] = "0000000000000000"
c["sections"][0]["only_on"] = {"2012": ["other"], "odd": ["e2e"]}   # folders of the archive
c["sections"][1]["drives"] = ["other"]                              # the nightly dumps
json.dump(c, open(sys.argv[1], "w"))
PY
SHOT="2012/Изображения/Снимок экрана от 2012-07-18 19:20:21.png"
pb run e2e; code=$?
check "the run succeeds" [ $code -eq 0 ]
check "  and says what leaves the drive" grep -q "immich/db/nightly: no longer this drive's, .* to move to the history" "$T/err"
look
H=$(ls -d "$B"/.history/*/ | tail -n 1)
check "  a folder that is now another drive's is gone from this one" [ ! -e "$B/archive/2012" ]
check "  and is in the history, Cyrillic and colons intact" cmp -s "$SRC/$SHOT" "${H}archive/$SHOT"
check "  a folder named for this drive stays" [ "$(cat "$B/archive/odd/Case.jpg")" = upper ]
check "  a folder named for no drive stays" cmp -s "$SRC/2020/keep.jpg" "$B/archive/2020/keep.jpg"
check "  a section that is now another drive's is gone too" [ ! -e "$B/immich/db/nightly" ]
check "  and is in the history" [ -f "${H}immich/db/nightly/.immich" ]
check "  the dumps the runs make stay" dumps_unpack
check "  sha256sum accepts every file" sh -c "cd '$B' && sha256sum --check --quiet --strict SHA256SUMS"
check "  SHA256SUMS lists exactly the files held" listed_is_held
unlook
pb adopt e2e --section immich/db/nightly --from Old/Photos; code=$?
check "taking files over for a section of another drive is refused" [ $code -eq 2 ]
config 20000000
pb run e2e; code=$?
check "given back to this drive, the run succeeds" [ $code -eq 0 ]
look
check "  and both are on the drive again" [ -f "$B/archive/$SHOT" -a -f "$B/immich/db/nightly/.immich" ]
check "  SHA256SUMS lists exactly the files held" listed_is_held
unlook

echo "== two drives at once"
truncate -s 100M "$T/disk2.img"
LOOP2=$(losetup --find --show "$T/disk2.img")
mkntfs -Q -F -L second "$LOOP2" >/dev/null || { echo "mkntfs failed"; exit 2; }
udevadm trigger --action=change "$LOOP2"; udevadm settle
UUID2=$(blkid -s UUID -o value "$LOOP2")
for _ in $(seq 50); do [ -e "/dev/disk/by-uuid/$UUID2" ] && break; sleep 0.1; done
[ -e "/dev/disk/by-uuid/$UUID2" ] || { echo "no /dev/disk/by-uuid/$UUID2"; exit 2; }
python3 - "$T/config.json" "$UUID2" <<'PY'
import json, sys
c = json.load(open(sys.argv[1]))
c["drives"]["second"] = sys.argv[2]
c["sections"][0]["drives"] = ["e2e"]   # the second drive takes the dumps only
c["encrypted"][0]["drives"] = ["e2e"]
json.dump(c, open(sys.argv[1], "w"))
PY
pb adopt second --go; code=$?
check "a second drive is marked ready" [ $code -eq 0 ]
# Freeze the first drive's run while it reads a large new file back. Stopped a
# moment too early or too late it still holds the shared lock: then once more.
stopped() { [ "$(awk '{print $3}' "/proc/$1/stat" 2>/dev/null)" = T ]; }
frozen=no
for n in 1 2 3; do
  head -c 100000000 /dev/urandom > "$SRC/big/again-$n.bin"
  sleep 1.1
  "$PROGRAM" run e2e >"$T/out" 2>"$T/err" &
  first=$!
  for _ in $(seq 1500); do grep -q 'reading back' "$T/err" && break; sleep 0.02; done
  kill -STOP $first 2>/dev/null; sleep 0.2
  if stopped $first && flock -n "$T/run/lock" true; then frozen=yes; break; fi
  kill -CONT $first 2>/dev/null; wait $first
done
check "a run lets go of the shared lock while it reads its drive back" [ $frozen = yes ]
if [ $frozen = yes ]; then
  cp "$T/err" "$T/err-first"
  sleep 1.1
  timeout 120 "$PROGRAM" run second >"$T/out" 2>"$T/err"; code=$?
  check "meanwhile another drive is backed up from start to end" [ $code -eq 0 ]
  check "  and did not have to wait" no grep -q 'waiting for' "$T/err"
  check "  the first run is still where it was" stopped $first
  check "  and still holds its own drive" no flock -n "$T/run/e2e.lock" true
  kill -CONT $first; wait $first; code=$?
  check "the first run then finishes well" [ $code -eq 0 ]
  D2=$T/check2; mkdir -p "$D2"
  ntfs-3g "$LOOP2" "$D2" -o ro,umask=077 || exit 2
  check "  the second drive's files check out" sh -c "cd '$D2/um690-backup' && sha256sum --check --quiet --strict SHA256SUMS"
  check "  it has the dumps and not the photos" [ -f "$D2/um690-backup/immich/db/nightly/.immich" -a ! -e "$D2/um690-backup/archive" ]
  umount "$D2" || exit 2
  look
  check "  the first drive has the file it was reading" cmp -s "$SRC/big/again-$n.bin" "$B/archive/big/again-$n.bin"
  check "  and the list of checksums as the later run left it" cmp -s "$T/state/manifest.tsv" "$B/manifest.tsv"
  check "  sha256sum accepts every file" sh -c "cd '$B' && sha256sum --check --quiet --strict SHA256SUMS"
  unlook
  check "both drives' locks are free again" sh -c "flock -n '$T/run/lock' true && flock -n '$T/run/e2e.lock' true && flock -n '$T/run/second.lock' true"
fi

echo "== at the end"
check "the drive is unmounted" no mounted
look
check "sha256sum accepts every file" sh -c "cd '$B' && sha256sum --check --quiet --strict SHA256SUMS"
check "SHA256SUMS lists exactly the files held" listed_is_held
check "what only the drive had is untouched" [ "$(cat "$D/Old/Photos/only-on-drive.jpg")" = "only here" -a "$(head -c 5 "$D/Old/Photos/twin.jpg")" = BBBBB ]
check "  the film too" cmp -s "$T/film.mkv" "$D/Movies/film.mkv"
check "the top of the drive has only the old folders and um690-backup" [ "$(ls "$D" | tr '\n' ' ')" = "Movies Old um690-backup " ]
unlook

echo
echo "$pass passed, $fail failed"
[ $fail -eq 0 ]
