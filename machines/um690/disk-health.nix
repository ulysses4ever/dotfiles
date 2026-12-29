# disk-health.nix — smartd watches the two disks inside um690. When one of them
# reports trouble, artem gets a notice on the desktop and an email, by way of
# an issue in this repository that does not say which disk (2026-12-28).
#
# What counts as trouble: the disk's own health verdict turning bad, a usage
# figure crossing its maker's threshold, new entries in its error log, sectors
# it cannot read. Each kind of problem is told daily while it lasts (the email
# every third day); `journalctl -u smartd` has every reading.
#
# The USB backup drives are not listed: they are attached for an hour a month.
# Their own backup run asks them instead (photo-backup.nix).
{ pkgs, ... }:

let
  notify = pkgs.writeShellScript "smartd-notify" ''
    # photo-backup.nix knows how to send it.
    /run/current-system/sw/bin/photo-backup alert "a disk reports trouble" || true
    uid=$(${pkgs.coreutils}/bin/id -u artem) || exit 0
    [ -S "/run/user/$uid/bus" ] || exit 0
    ${pkgs.util-linux}/bin/runuser -u artem -- ${pkgs.coreutils}/bin/env \
      DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
      ${pkgs.libnotify}/bin/notify-send -u critical -t 0 -a smartd \
      "Disk problem: ''${SMARTD_DEVICE:-?}" "''${SMARTD_MESSAGE:-smartd gave no message}"
  '';
  # -a: health, attributes, error and self-test logs. No mail: the script.
  watch = "-a -m <nomailer> -M daily -M exec ${notify}";
in
{
  services.smartd = {
    enable = true;
    autodetect = false; # or a USB drive that comes and goes is reported as lost
    # The notice below, instead of the module's line on every terminal and its xmessage window.
    notifications.wall.enable = false;
    notifications.x11.enable = false;
    devices = [
      { device = "/dev/disk/by-id/nvme-eui.00000000000000000026b7381c94f625"; options = watch; } # system, Kingston 512 GB
      { device = "/dev/disk/by-id/wwn-0x5001b44dd445d9d0"; options = watch; }                    # data, WD Green 2 TB
    ];
  };
}
