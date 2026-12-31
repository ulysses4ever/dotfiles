# photo-backup.nix — the photo archives, Immich's library and database, and an
# encrypted copy of ~/Dropbox on USB drives that are plugged in only for the
# backup (2026-12-27).
#
# Two drives are Artem's and two are Julia's (2026-12-29). Each pair holds its
# owner's archive and that person's folder of Immich's library; the database
# dumps go to all four, and Dropbox to Artem's. What a drive holds of a folder
# that is no longer its own moves to its history at the next run.
#
# Plugging a drive in starts photo-backup@<name>: it mounts the drive,
# dumps the database, copies what is new, reads the copies back against
# SHA-256 sums, unmounts, and tells artem's desktop it is safe to unplug. A
# drive left attached is refreshed at 03:30. What a run replaces or removes
# stays on the drive under um690-backup/.history for 90 days, database dumps
# included; a run that would replace or remove over 1,000 files (or 5%) of a
# section stops and asks for `sudo photo-backup run <name> --force <section>`.
# Several drives at once: the copying goes one drive at a time, the reading
# back, which is hours on a drive's first run and then every 90 days, side by
# side (2026-12-30).
#
# The drives are plain NTFS and readable anywhere: um690-backup/archive or
# julia-archive, immich/library/<person>/<year>/<file>, immich/db/{fresh,nightly},
# and SHA256SUMS for `sha256sum --check`. Nothing outside um690-backup is touched.
# Only um690-backup/dropbox is encrypted: a restic repository, kept up to date
# on the server first and then copied like the rest. Its password is in
# /etc/photo-backup/dropbox-password, made by hand, and nowhere on the drives:
# without a copy of it somewhere else, a dead server takes that part along.
#
# A copy of everything, both people's, is in Amazon S3 as well, in its coldest
# class, Glacier Deep Archive (2026-12-31): cheap to keep, slow and dear to get
# back, for the day the server and the drives are gone. photo-backup-cloud
# uploads what is new every night. All of it is encrypted here first (rclone's
# crypt, names too) with the same password as the Dropbox copy. What is
# replaced or deleted stays in the bucket for a year, and the key on this
# server can neither erase it sooner nor see any other bucket. The bucket, the
# key and a cost alert were made by hand; the key is in
# /etc/photo-backup/aws-credentials.
#
#   photo-backup status          when each drive was last backed up, and the cloud
#   sudo photo-backup run NAME   back up now (it also starts by itself)
#   sudo photo-backup cloud      upload to the cloud now (it also starts by itself)
#   sudo photo-backup restore-test
#                                load the newest database dumps into a throwaway
#                                PostgreSQL and decrypt all of the Dropbox copy
#                                (also weekly, by itself)
#   sudo photo-backup adopt NAME --section S --from FOLDER [--go]
#                                once per drive: take over files already on it
#   sudo photo-backup adopt NAME --go
#                                mark the drive ready; a run refuses it before
#
# A failure is a failed unit and a notice on the desktop at once. If it still
# stands at 10:00, photo-backup-reminder opens an issue in this repository,
# which GitHub mails to its owner (2026-12-28, 2026-12-31). The repository is
# public, so the issue says only what kind of thing failed.
{ config, lib, pkgs, ... }:

let
  pictures = "/mnt/data/artem/Pictures";
  immich = "${pictures}/immich-data";

  # File system UUIDs (`lsblk -o NAME,LABEL,UUID`).
  drives = {
    portable = "EAA4F316A4F2E44B";  # "Seagate Portable Drive", 1 TB
    plus = "92E47501E474E93D";      # "Seagate Backup Plus Drive", 1 TB
    toshiba-1 = "BC9288309287ECE8"; # "TOSHIBA EXT", 1 TB, model MQ04UBF100
    toshiba-2 = "64080B6B080B3B94"; # "TOSHIBA EXT", 1 TB, model MQ01UBD100
  };
  # Whose drive takes what. A section without `drives` goes to all of them.
  artems = [ "portable" "plus" ];
  julias = [ "toshiba-1" "toshiba-2" ];

  # The server's own pg_dump: a dump from another major version may not restore.
  postgres = config.services.postgresql.finalPackage;
  dbUrl = "postgresql:///immich?host=/run/postgresql&port=5432";
  asImmich = [ "runuser" "-u" "immich" "--" ];
  # Immich marks each of its folders; a folder without the mark is not the real one.
  immichFolder = name: { name = "immich/${name}"; source = "${immich}/${name}"; require = [ ".immich" ]; };

  settings = {
    sections = [
      { name = "archive"; source = "${pictures}/archive"; drives = artems; }
      { name = "julia-archive"; source = "${pictures}/julia-archive"; drives = julias; }
      # library/<person>: each person's folder goes to that person's drives. A
      # folder that is not named here, a new account's, goes to all four.
      (immichFolder "library" // { only_on = { artem = artems; julia = julias; }; })
      (immichFolder "profile")
      (immichFolder "upload")
      # Immich's own nightly dumps, 14 of them, 216 MB each. One that Immich
      # rotates out (or that is deleted on its admin page) stays in the
      # drive's history for 90 days like any other file.
      { name = "immich/db/nightly"; source = "${immich}/backups"; require = [ ".immich" ]; }
      # Waiting to go into Immich; the folder is meant to disappear.
      { name = "julia-to-upload"; source = "${pictures}/julia-to-upload"; optional = true; drives = julias; }
    ];
    # Encrypted on the way to the drives (restic). rclone's crypt cannot take
    # names over 143 bytes, and Dropbox has some.
    encrypted = [
      {
        name = "dropbox";
        source = "/home/artem/Dropbox";
        password_file = "/etc/photo-backup/dropbox-password";
        excludes = [ ".stversions" ".dropbox.cache" ];
        require = [ ".stfolder" ]; # Syncthing's mark that this is the real folder
        drives = artems;
      }
    ];
    inherit drives;
    # Takes every section, whoever's drives take it.
    cloud = {
      bucket = "s3:backup-8ef5b76a4e7e";
      storage_class = "DEEP_ARCHIVE";
      password_file = "/etc/photo-backup/dropbox-password";
      # The line takes about 28 MB/s up; by day leave most of it to people.
      bandwidth = "08:00,12M 23:30,off";
      env = {
        AWS_SHARED_CREDENTIALS_FILE = "/etc/photo-backup/aws-credentials";
        RCLONE_CONFIG_S3_TYPE = "s3";
        RCLONE_CONFIG_S3_PROVIDER = "AWS";
        RCLONE_CONFIG_S3_ENV_AUTH = "true";
        RCLONE_CONFIG_S3_REGION = "us-east-1";
        RCLONE_CONFIG_S3_NO_CHECK_BUCKET = "true"; # the key may not look at or make buckets
      };
    };
    state_dir = "/var/lib/photo-backup";
    mount_root = "/run/photo-backup";
    notify_user = "artem";
    alert_repo = "ulysses4ever/dotfiles"; # with notify_user's gh login
    # How to restore, for whoever holds a drive; each run puts the page on it.
    guide = "${./photo-backup/RESTORE.md}";
    db = {
      # What Immich's own backup runs (database-backup.service.js), so its
      # restore screen takes these files too.
      dump_command = asImmich ++ [ "pg_dump" "--clean" "--if-exists" "--dbname=${dbUrl}" ];
      version_command = asImmich ++ [ "psql" "--dbname=${dbUrl}" "-Atc" "SHOW server_version" ];
      immich_version_url = "http://localhost:${toString config.services.immich.port}/api/server/version";
      nightly_dir = "${immich}/backups";
    };
    # Would a restore work? Weekly, the newest dumps are loaded into a new,
    # empty PostgreSQL of the server's own package (so with its extensions),
    # in /var/tmp, as user immich; the row counts are compared with the live
    # database's. The live database is only read.
    restore_test = {
      as_user = "immich";
      role = "immich";
      live_db = dbUrl;
      preload =
        let v = config.services.postgresql.settings.shared_preload_libraries or [ ];
        in if builtins.isList v then lib.concatStringsSep "," v else toString v;
      tables = [ "asset" "asset_exif" "person" "asset_face" "album" "user" ];
    };
  };
  configFile = pkgs.writeText "photo-backup.json" (builtins.toJSON settings);

  # The program, kept only if its tests pass.
  program = pkgs.runCommand "photo-backup-program" {
    src = lib.fileset.toSource {
      root = ./photo-backup;
      fileset = lib.fileset.fileFilter (f: f.hasExt "py") ./photo-backup;
    };
    nativeBuildInputs = [ pkgs.python3 pkgs.rsync pkgs.gzip pkgs.coreutils pkgs.restic pkgs.rclone postgres ];
    # Tests that start a PostgreSQL, restic or rclone; they may not be skipped.
    PHOTO_BACKUP_NEED_POSTGRES = "1";
    PHOTO_BACKUP_NEED_RESTIC = "1";
    PHOTO_BACKUP_NEED_RCLONE = "1";
    PYTHONDONTWRITEBYTECODE = "1";
  } ''
    cp $src/*.py .
    # The files side by side: restic and PostgreSQL take their time.
    pids=
    for t in test_*.py; do
      python3 -W error::ResourceWarning -m unittest "''${t%.py}" > "$t.log" 2>&1 &
      pids="$pids $!"
    done
    failed=
    for pid in $pids; do wait "$pid" || failed=1; done
    tail -n 3 test_*.log
    if [ -n "$failed" ]; then cat test_*.log; exit 1; fi
    mkdir $out
    for f in *.py; do
      case $f in test_*) ;; *) cp "$f" $out/ ;; esac
    done
  '';

  photoBackup = pkgs.writeShellApplication {
    name = "photo-backup";
    runtimeInputs = [
      pkgs.python3 pkgs.rsync pkgs.ntfs3g pkgs.util-linux pkgs.gzip pkgs.coreutils
      pkgs.libnotify pkgs.systemd pkgs.smartmontools pkgs.restic pkgs.rclone pkgs.gh postgres
    ];
    text = ''
      export PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1
      export PHOTO_BACKUP_CONFIG="''${PHOTO_BACKUP_CONFIG:-${configFile}}"
      exec python3 ${program}/cli.py "$@"
    '';
  };

  job = { description, command, extra ? { } }: {
    inherit description;
    unitConfig.RequiresMountsFor = "/mnt/data";
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${photoBackup}/bin/photo-backup ${command}";
      StateDirectory = "photo-backup";
      UMask = "0077";
      Nice = 10;
      IOSchedulingClass = "idle";
    } // extra;
  };
in
{
  # For RESTORE.md: ntfs-3g mounts a drive by hand, restic opens the Dropbox copy,
  # rclone the cloud's.
  environment.systemPackages = [ photoBackup pkgs.ntfs3g pkgs.restic pkgs.rclone ];

  # A drive's arrival, and nothing else, starts its run: with SYSTEMD_WANTS on
  # "change" events too, opening the drive in a file manager started one. A
  # drive that is open on the desktop is skipped. A run refuses a drive that
  # `photo-backup adopt NAME --go` has not marked ready.
  # UDISKS_AUTO keeps a desktop automounter away from a drive the job mounts.
  services.udev.extraRules = lib.concatStrings (lib.mapAttrsToList (name: uuid: ''
    ACTION!="remove", SUBSYSTEM=="block", ENV{ID_FS_UUID}=="${uuid}", ENV{UDISKS_AUTO}="0", TAG+="systemd"
    ACTION=="add", SUBSYSTEM=="block", ENV{ID_FS_UUID}=="${uuid}", ENV{SYSTEMD_WANTS}+="photo-backup@${name}.service"
  '') drives);

  systemd.services."photo-backup@" = lib.recursiveUpdate
    (job {
      description = "Photo backup to the %i drive";
      command = "run %i";
      # Time to unmount when the run is stopped half way.
      extra.TimeoutStopSec = "5min";
    })
    {
      after = [ "postgresql.service" "immich-server.service" ];
      wants = [ "postgresql.service" ];
      # A rebuild must not cut a run short, nor start one.
      restartIfChanged = false;
      stopIfChanged = false;
    };

  # A drive that stays attached still gets every night's photos.
  systemd.services.photo-backup-nightly = {
    description = "Start a photo backup for each attached drive";
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${photoBackup}/bin/photo-backup nightly";
    };
  };
  systemd.timers.photo-backup-nightly = {
    wantedBy = [ "timers.target" ];
    timerConfig.OnCalendar = "03:30";
  };

  # The first upload takes a day or more; a run that was stopped goes on where
  # it was, and after a restart of the server that is a quarter of an hour later.
  systemd.services.photo-backup-cloud = lib.recursiveUpdate
    (job {
      description = "Photo backup to the cloud";
      command = "cloud";
      extra.TimeoutStopSec = "2min";
    })
    {
      wants = [ "network-online.target" ];
      after = [ "network-online.target" ];
      restartIfChanged = false;
      stopIfChanged = false;
    };
  systemd.timers.photo-backup-cloud = {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnCalendar = "04:15"; OnBootSec = "15min"; };
  };

  # Fails, with a notice, while a drive has had no backup for 90 days or the
  # cloud none for a week. Also sends out, by email, the failures that still
  # stand.
  systemd.services.photo-backup-reminder = {
    description = "Remind about a backup drive that has not been plugged in";
    wants = [ "network-online.target" ];
    after = [ "network-online.target" ];
    serviceConfig = {
      Type = "oneshot";
      User = "artem";
      ExecStart = "${photoBackup}/bin/photo-backup reminder";
    };
  };
  systemd.timers.photo-backup-reminder = {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnCalendar = "10:00"; Persistent = true; };
  };

  # Reads every file on the server against its checksum: a file whose contents
  # changed while its date did not has rotted, and the drives hold the good copy.
  systemd.services.photo-backup-verify-server = job {
    description = "Check the photo files on the server against their checksums";
    command = "verify-server";
  };
  systemd.timers.photo-backup-verify-server = {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnCalendar = "monthly"; Persistent = true; };
  };

  # A dump that cannot be loaded, or an encrypted copy that cannot be opened,
  # is no backup: try them out.
  systemd.services.photo-backup-restore-test = lib.recursiveUpdate
    (job {
      description = "Load the newest Immich database dumps into a throwaway PostgreSQL";
      command = "restore-test";
    })
    { after = [ "postgresql.service" ]; };
  systemd.timers.photo-backup-restore-test = {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnCalendar = "Sun 04:30"; Persistent = true; };
  };
}
