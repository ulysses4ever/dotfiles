{ config, lib, pkgs, ... }:

{

  imports =
    [
      ./bluetooth.nix
      ./touchpad.nix
    ];

  # Firmware, power
  boot.tmp.cleanOnBoot = true;
  boot.initrd.checkJournalingFS = false;
  hardware.enableAllFirmware = true;
  services.fwupd.enable = true;
  powerManagement.enable = true;

  # Laptop power button to suspend
  services.logind.settings.Login = {
    HandlePowerKey = "suspend";
  };

  # Brightness via Fn keys
  services.illum.enable = true;

  # A login on tty1 goes straight into Sway. (GDM, from modules/desktop.nix,
  # is the usual way in.) Sway refuses to start on the proprietary NVIDIA
  # driver unless told that it is unsupported.
  # TODO: Should be done in a more flexible way (e.g. Sway options in home-manager)
  environment.loginShellInit = ''
    if [ "$(tty)" = "/dev/tty1" ] ; then
        export QT_QPA_PLATFORM=wayland
        export MOZ_ENABLE_WAYLAND=1
        export MOZ_WEBRENDER=1
        export XDG_SESSION_TYPE=wayland
        export XDG_CURRENT_DESKTOP=sway
        export XCURSOR_THEME='Adwaita'
        export XCURSOR_SIZE=26
        exec sway${lib.optionalString (lib.elem "nvidia" config.services.xserver.videoDrivers) " --unsupported-gpu"}
    fi
  '';
}
