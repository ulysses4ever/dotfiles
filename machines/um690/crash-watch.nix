# crash-watch.nix — um690 restarts itself after a freeze and keeps a record of
# its temperatures. On 2026-12-31 it stopped at 13:29 without a trace in the log
# and was found switched off at 13:51, which the timer could not have helped.
#
# After an unplanned restart, see why the machine was reset, and what it was like
# until then:
#   journalctl -k -b 0 -g 'reset reason'
#   journalctl -b -1 -u temperatures -n 20
# "hardware watchdog timer expired" is a freeze that the timer below ended;
# "thermal" is overheating; the kernel's list is s5_reset_reason_txt in
# arch/x86/kernel/cpu/amd.c. A planned restart says "software wrote 0x6 to reset
# control register 0xCF9", but so did the one of 2026-12-31.
{ pkgs, ... }:

let
  # One line a minute: the highest of the readings taken every five seconds.
  temperatures = pkgs.writeShellScript "temperatures" ''
    sleep=${pkgs.coreutils}/bin/sleep
    files=() names=()
    for dir in /sys/class/hwmon/hwmon*; do # numbered anew at each start
      read -r chip < "$dir/name"
      case $chip in
        k10temp) name=cpu ;;
        amdgpu)  name=gpu ;;
        nvme)    name=ssd ;;
        spd5118) name=ram ;;
        *) continue ;;
      esac
      files+=("$dir/temp1_input") names+=("$name")
      # what the whole processor draws, in microwatts
      [ "$chip" = amdgpu ] && files+=("$dir/power1_input") names+=(power)
    done
    [ ''${#files[@]} -gt 0 ] || { echo "no sensors found"; exit 1; }
    while :; do
      highest=()
      for ((n = 0; n < 12; n++)); do
        for i in "''${!files[@]}"; do
          value=
          { read -r value < "''${files[i]}"; } 2>/dev/null
          [ "''${value:-0}" -gt "''${highest[i]:-0}" ] && highest[i]=$value
        done
        "$sleep" 5
      done
      line=
      for i in "''${!files[@]}"; do
        value=''${highest[i]:-0}
        if [ "''${names[i]}" = power ]
        then line+=" power $((value / 1000000)) W,"
        else line+=" ''${names[i]} $((value / 1000)) C,"
        fi
      done
      read -r load _ < /proc/loadavg
      echo "''${line# } load $load"
    done
  '';
in
{
  # systemd resets the processor's timer every minute; once it hasn't for two,
  # the processor restarts the machine, whatever state Linux is in.
  systemd.settings.Manager.RuntimeWatchdogSec = "2min";

  systemd.services.temperatures = {
    description = "Record temperatures once a minute";
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      ExecStart = temperatures;
      DynamicUser = true;
      Restart = "on-failure";
      RestartSec = "1min";
    };
  };
}
