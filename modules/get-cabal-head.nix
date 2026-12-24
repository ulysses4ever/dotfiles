{ config, lib, pkgs, ... }:

{
  systemd.services."get-cabal-head" = {
    enable = true;
    description = "Get cabal pre-release daily";
    path = with pkgs; [ wget gnutar gzip ];
    requires = [ "network-online.target" ];
    after = [ "network-online.target" ];
    script = ''
      set -eu
      # A fresh install has no ~/.local/bin, and every run failed at the cd.
      mkdir -p "$HOME/.local/bin"
      cd "$HOME/.local/bin"
      # Download and unpack aside, and only then replace cabal: a failed or
      # partial download leaves the previous cabal in place.
      tmp=$(mktemp -d .cabal-head.XXXXXX)
      trap 'rm -rf "$tmp"' EXIT
      wget -q --tries=3 --timeout=30 -O "$tmp/cabal-head.tar.gz" \
        https://github.com/haskell/cabal/releases/download/cabal-head/cabal-head-Linux-static-x86_64.tar.gz
      tar -xzf "$tmp/cabal-head.tar.gz" -C "$tmp"
      "$tmp/cabal" --version >/dev/null
      mv -f "$tmp/cabal" cabal
    '';
    serviceConfig = {
      Type = "oneshot";
      User = "artem";
      # On a laptop the timer often fires at the moment of resume, before
      # Wi-Fi is back, and wget fails with "network failure". Try again every
      # two minutes instead of waiting for the next day.
      Restart = "on-failure";
      RestartSec = "2min";
    };
    # Give up after 15 failures in an hour; the next daily run starts afresh.
    startLimitIntervalSec = 3600;
    startLimitBurst = 15;
  };

  # Run get-cabal-head daily at midnight or any time later if it hasn't been run yet
  systemd.timers."get-cabal-head" = {
    wantedBy = [ "timers.target" ];
      timerConfig = {
        Unit = "get-cabal-head.service";
        OnCalendar = "daily";
        Persistent = true;
      };
  };

}
