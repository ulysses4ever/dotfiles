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

  # Root logs in with this key when /home, and artem's own keys with it, is
  # unmounted: growing / at /home's expense, Dec 2026.
  users.users.root.openssh.authorizedKeys.keys = [
    "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABgQC9ROUiZuXiBhaQ46UK9Oj3aOWp57q/u3grK74KIZnreP+ehLj1e03RETMlPRgmafjaE8McNJt/CNx++T0uhtT2by+FgW13pb6s97RBTcb3Y4LCQK5SoW+CrtMXNJAbag1X+2YhpA/LYhsvzbQKMQ2RnEBkR2c8ftHpBkr0V+qA+9j3IiYxcv4dek9BWLmByRmrpYdMX8tB71BNbj4dEY40PkP3A8vxRHYwe1AQ3BJU664dtJcBCRXupYrLl+OWLx3wYrpe5n1gcqnh1AVnAoL+M79Hn1+egD28TRq5yGr5C3PzZv4bJpdLiIlEzuzBbVP/hzg3C0YziaBqqBwCn9orBnS66eQq8z4MU4kGa2DwDQ/M/4VOrpSnwjmmw7C8P/qLu6nlnyqwCFul/oRXUH0rmkBV6fPxBgw6FYPsJhHMlE+4j8q/laKUTmbrGKio13xYEdFUXT1BHICMS2N7JNKo/0HXR2Frj8XsV/d3ld0xzl3Gy9BNZUbOl/xL/gkNaXM= artem@lenovo-p14s"
  ];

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
