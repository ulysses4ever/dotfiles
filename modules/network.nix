{ config, lib, pkgs, mname, ... }:

{
  networking = {
    hostName = "${mname}"; # Define your hostname.

    # Either NetworkManager or wireless service -- not both! (they conflict)
    networkmanager.enable = true;
    #wireless.enable = true;  # Enables wireless support via wpa_supplicant.

    #networkmanager.wifi.backend = "iwd";
    #wireless.iwd.settings.General.UseDefaultInterface = true;

    # NetworkManager asks for addresses itself. A dhcpcd next to it, which
    # `interfaces.wlan0.useDHCP = true` used to start, doubled the routes and
    # logged "Address already in use" at every boot.
    useDHCP = false;
    # Not about DHCP: for an interface named here NixOS writes 40-wlan0.link,
    # and that keeps the Wi-Fi card called "wlan0" instead of wlp3s0 and the
    # like. The Wi-Fi profiles saved on um690 and lenovo-p14s are tied to it.
    interfaces.wlan0 = { };
  };

  # Open ports in the firewall.
  # networking.firewall.allowedTCPPorts = [ ... ];
  # networking.firewall.allowedUDPPorts = [ ... ];
  # Or disable the firewall altogether.
  networking.firewall.enable = false;

  # Announce myself as $hostname.local in a local network and help others to do the same
  # https://github.com/NixOS/nixpkgs/issues/98050#issuecomment-1471678276
  # resolvconf restarts nscd each time an interface brings a resolver. At boot
  # Ethernet, Wi-Fi, Tailscale and Docker arrive within seconds: every machine
  # sees 5 starts, exactly systemd's default limit of 5 in 10 s, and a sixth
  # leaves the unit failed (lenovo-p14s, 2026-12-27). The restarts are cheap.
  systemd.services.nscd.startLimitBurst = 30;

  networking.networkmanager.connectionConfig."connection.mdns" = 2;
  services.resolved = {
    enable = false;
  #   extraConfig = ''
  #     MulticastDNS=no
  #   '';
  };
     system.nssDatabases.hosts = lib.mkForce [
       "files"
       "mdns4_minimal [NOTFOUND=return]"
       "dns"
       "mdns4"
       "myhostname"
     ];
  services.avahi = { # this is more elaborated than suggeted on the github issue above
                     # to make ipv4 work
    enable = true;
    nssmdns4 = true;
    settings = {
      server = {
        use-ipv4 = true;
        use-ipv6 = false;
        allow-interfaces = [ "eno1" ];
      };
      publish = {
        disable-publishing = false;
        publish-addresses = true;
        publish-workstation = true;
      };
    };
    openFirewall = true;
  };

  # Enable the OpenSSH daemon.
  services.openssh.enable = true;


}
