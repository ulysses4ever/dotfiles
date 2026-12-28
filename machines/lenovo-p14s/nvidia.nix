# The NVIDIA Quadro P520 (Pascal, 2G) beside the Intel GPU.
#
# The card has no screen outputs of its own (all five connectors are on the
# Intel GPU), so it can only render on request. The proprietary driver cannot
# put it to sleep: asked to, it reports "Runtime D3: Not supported" and keeps
# the card at full power. With no driver bound, the kernel cuts the card's
# power within seconds. So the driver is not loaded at boot:
#
#   gpu on               load the driver
#   gpu off              unload it; the card powers down
#   gpu run <program>    both, around one program rendered on the card
#   gpu status
{ config, pkgs, ... }:

let
  gpu = pkgs.writeShellApplication {
    name = "gpu";
    runtimeInputs = [ pkgs.coreutils pkgs.kmod config.hardware.nvidia.package.bin ];
    text = ''
      card=
      for d in /sys/bus/pci/devices/*; do
        if [ "$(cat "$d/vendor")" = 0x10de ] && [ "$(cat "$d/class")" = 0x030200 ]; then card=$d; fi
      done
      [ -n "$card" ] || { echo "gpu: no NVIDIA 3D controller found" >&2; exit 1; }

      as_root() { if [ "$(id -u)" = 0 ]; then "$@"; else /run/wrappers/bin/sudo "$@"; fi; }
      loaded() { [ -d /sys/module/nvidia ]; }

      status() {
        if loaded; then
          echo "on: $(nvidia-smi --query-gpu=name,temperature.gpu,memory.used --format=csv,noheader 2> /dev/null || echo "driver loaded, but nvidia-smi gets no answer")"
        else
          echo "off: driver not loaded, card power state $(cat "$card/power_state")"
        fi
      }

      # Programs that have the card open, as "name(pid)".
      holders() {
        local n d p want=(-lname '/dev/nvidia*')
        for n in /sys/class/drm/card[0-9]* /sys/class/drm/renderD*; do
          if [ "$(readlink -f "$n/device")" = "$(readlink -f "$card")" ]; then
            want+=(-o -lname "/dev/dri/$(basename "$n")")
          fi
        done
        as_root ${pkgs.findutils}/bin/find /proc/[0-9]*/fd -maxdepth 1 \( "''${want[@]}" \) -printf '%h\n' 2> /dev/null \
          | sort -u \
          | while read -r d; do
              p=''${d%/fd}
              echo "$(cat "$p/comm" 2> /dev/null)(''${p#/proc/})"
            done \
          | paste -sd' '
      }

      on() {
        if ! loaded; then
          # nvidia_drm brings nvidia_modeset and nvidia with it.
          as_root modprobe nvidia_drm
          as_root modprobe nvidia_uvm
        fi
        for _ in $(seq 50); do [ -e /dev/nvidiactl ] && break; sleep 0.1; done
      }

      off() {
        if loaded; then
          # Xwayland leaves 10 s after its last window; give holders that long.
          h=$(holders)
          for _ in $(seq 15); do [ -z "$h" ] && break; sleep 1; h=$(holders); done
          if [ -n "$h" ]; then
            echo "gpu: the card is still in use by: $h" >&2
            echo "gpu: close them and run 'gpu off' again" >&2
            return 1
          fi
          for m in nvidia_drm nvidia_modeset nvidia_uvm nvidia; do
            if [ -d "/sys/module/$m" ]; then as_root rmmod "$m"; fi
          done
          # The device files do not go away with the driver.
          as_root ${pkgs.bash}/bin/bash -c 'rm -rf /dev/nvidia*'
        fi
        echo auto | as_root tee "$card/power/control" > /dev/null
        for _ in $(seq 100); do [ "$(cat "$card/power_state")" = D3cold ] && break; sleep 0.1; done
      }

      case "''${1:-status}" in
        on) on; status ;;
        off) off; status ;;
        status) status ;;
        run)
          shift
          [ $# -gt 0 ] || { echo "usage: gpu run <program> [arguments]" >&2; exit 2; }
          was_on=0
          if loaded; then was_on=1; fi
          on
          rc=0
          nvidia-offload "$@" || rc=$?
          if [ "$was_on" = 0 ]; then off || true; fi
          exit "$rc"
          ;;
        *) echo "usage: gpu on | off | status | run <program> [arguments]" >&2; exit 2 ;;
      esac
    '';
  };
in
{
  services.xserver.videoDrivers = [ "nvidia" ];
  hardware.nvidia = {
    modesetting.enable = true;
    # The open kernel modules start at Turing, one generation after Pascal.
    open = false;
    # NVIDIA's current drivers (590 and later) no longer know Pascal cards and
    # ignore this one; the 580 legacy branch is the last that drives it.
    package = config.boot.kernelPackages.nvidiaPackages.legacy_580;
    prime = {
      # `nvidia-offload <program>` renders that program on the card.
      offload.enable = true;
      offload.enableOffloadCmd = true;
      # Bus IDs come from lspci, under 3D or VGA.
      nvidiaBusId = "PCI:45@0:0:0";
      intelBusId = "PCI:0@0:2:0";
    };
  };

  # NixOS lists the driver's modules for loading at boot, and udev would load
  # `nvidia` for the card anyway. The blacklist stops both; naming a module to
  # modprobe, as `gpu on` does, still loads it.
  boot.blacklistedKernelModules = [ "nvidia" "nvidia_modeset" "nvidia_drm" "nvidia_uvm" ];

  services.udev.extraRules = ''
    # With no driver bound, the kernel may power the card down.
    ACTION=="add|unbind", SUBSYSTEM=="pci", ATTR{vendor}=="0x10de", ATTR{class}=="0x030200", TEST=="power/control", ATTR{power/control}="auto"
    # GNOME (the login screen too) opens every graphics card that appears and
    # keeps it, which would block `gpu off`. This card drives no screen.
    SUBSYSTEM=="drm", KERNEL=="card[0-9]*", DRIVERS=="nvidia", TAG+="mutter-device-ignore"
  '';

  environment.systemPackages = [ gpu ];
}
