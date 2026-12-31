# Getting the photos and Immich back

For whoever holds one of the four USB backup drives of um690 (Artem's home
server). The newest copy of this page is on each drive as
`um690-backup/HOW-TO-RESTORE.md` and in the dotfiles repository
(`github.com/ulysses4ever/dotfiles`, `machines/um690/photo-backup/RESTORE.md`).

## What a drive holds

Two drives are Artem's (`portable`, `plus`) and two are Julia's (`toshiba-1`,
`toshiba-2`). Each pair holds its owner's photos, so getting everything back
takes one drive of each pair. `um690-backup/last-backup.txt` names the drive.

Plain files on NTFS, readable on any computer, under `um690-backup/`:

| Folder | On | What |
|---|---|---|
| `archive/` | Artem's | the photo archive up to 2025, as it was on the server |
| `julia-archive/` | Julia's | Julia's photo archive, as it was on the server |
| `immich/library/<person>/<year>/` | that person's | every photo and video the phones sent to Immich |
| `immich/profile/`, `immich/upload/` | all | Immich's profile pictures and unfinished uploads |
| `immich/db/fresh/`, `immich/db/nightly/` | all | dumps of Immich's database: albums, people, descriptions, who owns what |
| `julia-to-upload/` | Julia's | photos waiting to go into Immich |
| `dropbox/` | Artem's | `~/Dropbox`, encrypted; part 5 says how to open it |
| `.history/<date>_<time>/` | all | files that a backup run replaced or removed, kept 90 days |
| `SHA256SUMS` | all | a checksum of every file; `last-backup.txt` says when the drive was last filled |

To check a drive: `cd um690-backup && sha256sum --check --quiet SHA256SUMS`
(an hour and a half; no output means every file is intact). Windows shows
all but 299 old screenshots whose names contain a colon.

To get photos without Immich, copy `archive/` or `julia-archive/`, and
`immich/library/`. Nothing else is needed to look at them.

## 1. One photo was deleted or damaged

Find it on a drive in the same place as on the server; if it was changed or
deleted during the last 90 days, the earlier version is under
`.history/<date>_<time>/<the same path>`.

- A file of the archive: copy it back with its date (`cp -p`) to
  `/mnt/data/artem/Pictures/archive/...`. Immich picks it up at its next
  library scan.
- A photo deleted in Immich: upload the file again in Immich's web page.
  Do not copy it into `immich-data/library` by hand; Immich only knows files
  it stored itself.
- A file that `photo-backup status` or a notice calls damaged on the server:
  copy the drive's file over it with `cp -p`. Do not run a backup first.

## 2. The data disk died (`/mnt/data`), the rest of um690 works

The database is on the other disk and is newer than the drive: photos taken
since the drive's last backup are in Immich's lists, but their files are
gone unless a phone still has them.

1. Keep the backup job away from the drives while restoring:
   `sudo systemctl mask --runtime photo-backup@{portable,plus,toshiba-1,toshiba-2}.service`
2. New disk: ext4, mounted at `/mnt/data`; put its UUID in
   `machines/um690/hardware-configuration.nix` and rebuild.
3. `sudo systemctl stop immich-server immich-machine-learning`
4. Mount a drive read-only and copy back what it holds (`<UUID>`:
   `lsblk -o NAME,LABEL,UUID`). Do this with one of Artem's drives and again
   with one of Julia's: each brings its own folders.

       sudo mkdir -p /run/restore
       sudo ntfs-3g -o ro,umask=077 /dev/disk/by-uuid/<UUID> /run/restore
       B=/run/restore/um690-backup; P=/mnt/data/artem/Pictures
       sudo mkdir -p $P/immich-data/{library,profile,upload,backups,thumbs,encoded-video}
       for d in archive julia-archive julia-to-upload; do [ -d $B/$d ] && sudo rsync -rtl --info=progress2 $B/$d/ $P/$d/; done
       for d in library profile upload; do sudo rsync -rtl --info=progress2 $B/immich/$d/ $P/immich-data/$d/; done
       sudo rsync -rtl $B/immich/db/nightly/ $P/immich-data/backups/
       sudo umount /run/restore

   After the second drive:

       sudo touch $P/immich-data/thumbs/.immich $P/immich-data/encoded-video/.immich
       sudo chown -R immich:users $P/archive $P/immich-data && sudo chown immich:immich $P/immich-data && sudo chmod 700 $P/immich-data
       sudo chown -R artem:users $P/julia-archive $P/julia-to-upload

5. `sudo systemctl start immich-server immich-machine-learning`, then in
   Immich: Administration, Jobs, run "Extract metadata" for all (it writes
   the video halves of live photos again; they are not on the drive), then
   "Generate thumbnails" and "Transcode videos" for missing items.
6. `sudo systemctl unmask --runtime photo-backup@{portable,plus,toshiba-1,toshiba-2}.service`.
   The next backup run reads every file on the server again; that is expected.

## 3. The whole server died, a drive survived

1. Install NixOS on the new machine from the dotfiles repository
   (`nixos-rebuild switch --flake .#um690` after putting the new disks into
   `machines/um690/hardware-configuration.nix`). That brings Immich, its
   PostgreSQL with the right extensions, and the backup job. Use the same
   Immich version as the dump or a newer one: the version is in the dump's
   name (`...-v3.4.3-pg15.20.sql.gz`).
2. **Before plugging a drive in**, mask the backup job as in step 1 of
   part 2. An empty new server must not run a backup onto the only copy.
   (The job would refuse anyway: it stops when a folder is missing or when
   more than 5% of a section would be removed. Do not use `--force` here.)
3. Copy the files back as in part 2, steps 3 and 4.
4. Load the newest database dump, as PostgreSQL's superuser, into the empty
   database that the installation made:

       sudo systemctl stop immich-server immich-machine-learning
       gzip -dc $P/immich-data/backups/<newest>.sql.gz | sudo -u postgres psql -d immich -q -o /dev/null

   (`um690-backup/immich/db/fresh/` on the drive has a dump made by the last
   backup run itself; take whichever is newer.) There should be no errors.
   Only a dump made before 2026-12-28 21:00 gives three harmless ones that
   mention `vectors`, an extension Immich no longer used.
5. Start Immich and regenerate thumbnails as in part 2, step 5. People,
   albums and descriptions are as they were at the time of the dump.
6. With one of Artem's drives mounted again, get Dropbox back (part 5) and give the backup job its password and its
   encrypted copy again, so that it goes on where it stopped:

       sudo install -d -m 700 /etc/photo-backup /var/lib/photo-backup/encrypted
       sudoedit /etc/photo-backup/dropbox-password      # the password, one line
       sudo chmod 600 /etc/photo-backup/dropbox-password
       sudo cp -r /run/restore/um690-backup/dropbox /var/lib/photo-backup/encrypted/

7. Unmask the backup job.

Every Sunday um690 loads the newest dumps into an empty PostgreSQL, compares
the row counts with the live database, and decrypts all of the Dropbox copy
(`photo-backup status`, line "database"), so this is tried out weekly.

The whole of part 3 can be rehearsed without touching the real Immich:
`sudo bash machines/um690/photo-backup/restore-rehearsal.sh /dev/disk/by-uuid/<UUID>`
loads the drive's newest dump into a throwaway PostgreSQL, starts a second
Immich over it and the drive's files, and compares what that Immich serves
with the drive's checksums. It counts the other person's photos apart.

## 4. The house is gone

The drives that were not in the house, one of each pair, are the copy. Do
part 3 on a new machine. The dotfiles are on GitHub.

If there is no drive left either, everything, both people's, is in Amazon S3.
You need two things: the login to Artem's AWS account, and the password from
part 5, which is also the password of the cloud copy. Without the password
nobody can read it, Amazon included.

The files are in the coldest class (Glacier Deep Archive). They must be thawed
first, which takes up to two days, and then downloaded. For all of it, about
1.1 TB, that costs about $3 for the thaw and about $90 for the download; take
one folder at a time if you do not need everything at once.

1. In the [AWS console](https://console.aws.amazon.com), open S3 for the name
   of the bucket (`backup-` and 12 characters), then IAM, the user
   `um690-backup`, Security credentials, and make an access key. The old one
   went with the server.
2. Install [rclone](https://rclone.org) (Linux, macOS, Windows) and tell it
   about the bucket and the password:

       rclone config create amazon s3 provider=AWS region=us-east-1 access_key_id=<ID> secret_access_key=<KEY>
       rclone config create cloud crypt remote=amazon:<BUCKET>/um690-backup password='<PASSWORD>' --obscure

3. Look around. Names, sizes and the list of checksums need no thaw:

       rclone lsf cloud:                                   # archive, julia-archive, immich, dropbox, ...
       rclone lsf -R cloud:immich/library/julia/2026
       rclone cat cloud:manifest.tsv.gz | gzip -dc > manifest.tsv     # name, size, date, SHA-256

4. Ask for the thaw, here for 14 days, of everything:

       rclone backend restore amazon:<BUCKET>/um690-backup -o priority=Bulk -o lifetime=14

   or of one folder, by its encrypted name, which the first command prints:

       rclone cryptdecode --reverse cloud: immich/db/nightly
       rclone backend restore amazon:<BUCKET>/um690-backup/<ENCRYPTED NAME> -o priority=Bulk -o lifetime=14

   `-o priority=Standard` takes 12 hours instead of 48 and costs eight times
   as much. This prints how many files are still on their way:

       rclone backend restore-status amazon:<BUCKET>/um690-backup | grep -c '"IsRestoreInProgress": true'

5. Download. rclone decrypts on the way; start it again if it is cut off:

       rclone copy cloud:immich/library restored/immich/library --progress

   The result has the same folders as `um690-backup/` on the drives, so go on
   with part 3 from there. The cloud has Immich's nightly database dumps
   (`immich/db/nightly`) and not the ones the drives' runs make.
   `by-hand` holds single files that were put there once and are not on the
   server; the nightly job leaves them alone.

Once a year the nightly job thaws a few files of every folder, brings them
back and compares them (`photo-backup status`, line "cloud"), so steps 4 and
5 are tried out.

A file that was deleted or replaced on the server stays in the bucket for a
year as an old version. The server's key cannot see those; the AWS console
can ("Show versions"), and so can rclone with a key of the account's owner
and `--s3-versions`.

## 5. Dropbox

`um690-backup/dropbox/` is a [restic](https://restic.net) repository: one
program, for Linux, macOS and Windows, opens it. It needs the password that
is in `/etc/photo-backup/dropbox-password` on the server and in Artem's
password manager. The password is not on the drive, and without it nobody can
open this folder. The cloud copy (part 4) has the same password.

    restic -r um690-backup/dropbox --no-lock snapshots             # which days there are, 90 back
    restic -r um690-backup/dropbox --no-lock ls latest             # what is in it
    restic -r um690-backup/dropbox --no-lock restore latest --target out
    restic -r um690-backup/dropbox --no-lock restore latest --target out --include Dropbox/Notes

The files come out under `out/Dropbox/`.

## What is not on the drives

Immich's thumbnails and transcoded videos (it makes them again), `Documents`,
music, videos, Paperless, the finance ledger (it is on GitHub).
