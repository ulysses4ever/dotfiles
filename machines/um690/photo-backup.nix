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
#   photo-backup status          when each drive was last backed up
#   sudo photo-backup run NAME   back up now (it also starts by itself)
#   sudo photo-backup restore-test
#                                load the newest database dumps into a throwaway
#                                PostgreSQL and decrypt all of the Dropbox copy
#                                (also weekly, by itself)
#   sudo photo-backup adopt NAME --section S --from FOLDER [--go]
#                                once per drive: take over files already on it
#   sudo photo-backup adopt NAME --go
#                                mark the drive ready; a run refuses it before
#
# A failure is a failed unit, a notice on the desktop, and an issue in this
# repository, which GitHub mails to its owner (2026-12-28). The repository is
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
      # FOR NOW her folder stays on his two drives as well, until her own two
      # are filled and checked. Then: julia = julias.
      (immichFolder "library" // { only_on = { artem = artems; julia = julias ++ artems; }; })
      (immichFolder "profile")
      (immichFolder "upload")
      # Immich's own nightly dumps, 14 of them, 216 MB each. One that Immich
      # rotates out (or that is deleted on its admin page) stays in the
      # drive's history for 90 days like any other file.
      { name = "immich/db/nightly"; source = "${immich}/backups"; require = [ ".immich" ]; }
      # Waiting to go into Immich; the folder is meant to disappear.
      # FOR NOW on all four, like her folder above. Then: drives = julias.
      { name = "julia-to-upload"; source = "${pictures}/julia-to-upload"; optional = true; }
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
    nativeBuildInputs = [ pkgs.python3 pkgs.rsync pkgs.gzip pkgs.coreutils pkgs.restic postgres ];
    # Tests that start a PostgreSQL or restic; they may not be skipped.
    PHOTO_BACKUP_NEED_POSTGRES = "1";
    PHOTO_BACKUP_NEED_RESTIC = "1";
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
      pkgs.libnotify pkgs.systemd pkgs.smartmontools pkgs.restic pkgs.gh postgres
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
  # For RESTORE.md: ntfs-3g mounts a drive by hand, restic opens the Dropbox copy.
  environment.systemPackages = [ photoBackup pkgs.ntfs3g pkgs.restic ];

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

  # Fails, with a notice, while a drive has had no backup for 90 days. Also sends
  # out failures that still stand, in case GitHub was out of reach at the time.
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
