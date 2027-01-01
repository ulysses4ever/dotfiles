# crash-watch.nix — um690 restarts itself after a freeze. On 2026-12-31 it stopped at 13:29 without a trace in the log
# and was found switched off at 13:51, which the timer could not have helped.
#
# After an unplanned restart, see why the machine was reset:
#   journalctl -k -b 0 -g 'reset reason'
# "hardware watchdog timer expired" is a freeze that the timer below ended;
# "thermal" is overheating; the kernel's list is s5_reset_reason_txt in
# arch/x86/kernel/cpu/amd.c. A planned restart says "software wrote 0x6 to reset
# control register 0xCF9", but so did the one of 2026-12-31.
{ ... }:

{
  # systemd resets the processor's timer every minute; once it hasn't for two,
  # the processor restarts the machine, whatever state Linux is in.
  systemd.settings.Manager.RuntimeWatchdogSec = "2min";
}
