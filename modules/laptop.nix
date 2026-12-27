{ config, lib, pkgs, ... }:

{

  imports =
    [
      ./bluetooth.nix
      ./touchpad.nix
    ];

  # Firmware, power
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
}
