# Edit this configuration file to define what should be installed on
# your system.  Help is available in the configuration.nix(5) man page
# and in the NixOS manual (accessible by running ‘nixos-help’).

{ config, pkgs, inputs, mname, pkgsUnstable, ... }:

{
  imports =
    [
      ./hardware-configuration.nix # Include the results of the hardware scan.
      ./syncthing.nix
      ./server.nix
      # The Arturia MicroLab mk3 plays a grand piano, live (2026-11-07).
      ./piano.nix
      ../../modules/standard.nix
      ../../modules/bluetooth.nix
      ../../modules/docker.nix
    ];

  # pkgsUnstable comes from modules/nix.nix, which standard.nix pulls in.

  # environment.systemPackages = [ pkgsUnstable.haskell.compiler.ghc9121 ];
  environment.systemPackages = with pkgs; [

    # Rocq; coq is the compatibility binaries (coqc, coqtop)
    (rocq-core.withPackages (ps: [ ps.stdlib ps.coq ]))
  ];

  # systemd.services.hermes-gateway = {
  #   description = "Start hermes gateway";
  #   after = [ "docker.service" ];
  #   requires = [ "docker.service" ];
  #   wantedBy = [ "multi-user.target" ];
  #   serviceConfig = {
  #     Type = "oneshot";
  #     # Use full paths for binaries in NixOS systemd units
  #     ExecStart = "${pkgs.docker}/bin/docker exec hermes hermes gateway run";
  #     RemainAfterExit = true;
  #   };
  # };

  # Performance benchmarking requires predictable CPU frequency
  # "performance" governor is supposed to disable CPU frequency scaling among other things
  powerManagement.cpuFreqGovernor = "ondemand"; # default is "ondemand"
  # If using GNOME, disable power-profiles-daemon
  # services.power_profiles_daemon.enable = false;

  # This value determines the NixOS release from which the default
  # settings for stateful data, like file locations and database versions
  # on your system were taken. It‘s perfectly fine and recommended to leave
  # this value at the release version of the first install of this system.
  # Before changing this value read the documentation for this option
  # (e.g. man configuration.nix or on https://nixos.org/nixos/options.html).
  system.stateVersion = "23.11"; # Did you read the comment?

}
