{ config, pkgs, lib, inputs, mname, pkgsUnstable, ... }:

{

  #######################################################################################
  #
  #   Imports
  #

  imports =
    [
      ./hardware-configuration.nix
      ./syncthing.nix
      ../../modules/standard.nix
      ../../modules/laptop.nix
      ../../modules/docker.nix
    ];

  # pkgsUnstable comes from modules/nix.nix, which standard.nix pulls in.

  #######################################################################################
  #
  #   Boot, kernel
  #

  # systemd-boot stays on the ESP (/efi); what it starts lives on the XBOOTLDR
  # partition (/boot). See hardware-configuration.nix.
  boot.loader.efi.efiSysMountPoint = "/efi";
  boot.loader.systemd-boot.xbootldrMountPoint = "/boot";
  boot.loader.systemd-boot.configurationLimit = 10;

  # The Windows partitions of this dual boot
  boot.supportedFilesystems = [ "ntfs" ];

  # probing kernel during freezes (debug)
  boot.kernel.sysctl."kernel.sysrq" = 1;

  #######################################################################################
  #
  #   Graphics: Intel plus an NVIDIA Quadro P520
  #

  services.xserver.videoDrivers = [ "nvidia" ];
  hardware.nvidia.modesetting.enable = true;
  # Quadro P520 is Pascal, while open drivers support archs starting with Turing (one arch later than Pascal :'-()
  hardware.nvidia.open = false;
  # NVIDIA's current drivers (590 and later) no longer know Pascal cards and
  # ignore this one; the 580 legacy branch is the last that drives it.
  hardware.nvidia.package = config.boot.kernelPackages.nvidiaPackages.legacy_580;
  hardware.nvidia.prime = {
    # The card has no screen outputs of its own (they are all on the Intel
    # GPU), so it can only render on request: `nvidia-offload <program>`.
    offload.enable = true;
    offload.enableOffloadCmd = true;
    # Bus IDs come from lspci, under 3D or VGA.
    nvidiaBusId = "PCI:45@0:0:0";
    intelBusId = "PCI:0@0:2:0";
  };

  #######################################################################################
  #
  #   Services, programs
  #

  services.udev.extraRules = ''
    KERNEL=="hidraw*", SUBSYSTEM=="hidraw", MODE="0660", GROUP="users", TAG+="uaccess", TAG+="udev-acl"
  '';

  services.tailscale.enable = true;

  programs.nano.nanorc = ''
    set nowrap
    set softwrap
    set linenumbers
    set tabsize 2
    set tabstospaces
    set autoindent
    include "${pkgs.nano}/share/nano/extra/*"
  '';

  # the one true editor
  environment.variables.EDITOR = "vim";

  # Virtual machines: libvirt with virt-manager
  programs.virt-manager.enable = true;
  virtualisation.libvirtd.enable = true;
  users.users.artem.extraGroups = [ "libvirtd" ];
  # Qemu uefi support (NixOS wiki)
  systemd.tmpfiles.rules = [ "L+ /var/lib/qemu/firmware - - - - ${pkgs.qemu}/share/qemu/firmware" ];

  environment.systemPackages = with pkgs; [
    qemu
    pkgsUnstable.github-copilot-cli
  ];

  # The NixOS release this machine was first installed with: it sets the
  # defaults for stateful data. Leave it as it is.
  system.stateVersion = "20.09";

}
