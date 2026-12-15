# course-previews.nix — a `quarto preview` of each course site taught this
# term, running all the time (Artem, 2026-12-15: "I need them running all the
# time"). Loopback only, and published on the tailnet like course-status.nix:
# a preview renders drafts, an assignment not yet released among them, so it
# is not bound to every interface the way `make preview` over ssh does.
#
# Each site previews on its own port, 4000 and the course number, which its
# `_quarto.yml` names (`project: preview: port:`); the same port is given
# here, so the desktop browses http://localhost:4130/ and a phone
# http://um690:4130/ over the tailnet. A preview follows its checkout: a
# branch checked out, a file edited, and it re-renders as it does by hand.
#
# While these run, `make preview` by hand in the same site finds its port
# taken. `make check` renders a copy and does not touch them; `make render`
# in place does, and `~/edu/scripts/preview-fresh.py` says when that left a
# page stale.
#
# Next term: change the list.
{ config, lib, pkgs, ... }:

let
  edu = "/home/artem/edu";
  sites = {
    "120" = { dir = "cmsc-120-oop-in-java"; port = 4120; };
    "130" = { dir = "cmsc-130-java-gui"; port = 4130; };
    "275" = { dir = "dgfr-275-comp-networks"; port = 4275; };
  };

  unit = course: site: lib.nameValuePair "course-preview-${course}" {
    description = "quarto preview of ${site.dir}, on port ${toString site.port}";
    wantedBy = [ "multi-user.target" ];
    after = [ "network.target" ];
    # nix-shell builds the site's shell.nix, which pins its own nixpkgs
    # (config/nixpkgs.nix) and brings quarto 1.7.30 and texlive, the same as
    # CI. git because quarto asks it about the project.
    path = with pkgs; [ nix git bash coreutils ];
    serviceConfig = {
      # As artem, for the reason course-status.nix gives: his checkouts. And it
      # writes them: _site and .quarto, as a preview by hand does.
      User = "artem";
      WorkingDirectory = "${edu}/${site.dir}/website";
      ExecStart = "${pkgs.nix}/bin/nix-shell --run "
        + "'exec quarto preview --host 127.0.0.1 --port ${toString site.port} --no-browser'";
      Environment = [ "NIX_PATH=nixpkgs=flake:nixpkgs" ];
      # A preview dies on a render error it cannot recover from, or when the
      # site is mid-checkout; it comes back on its own.
      Restart = "always";
      RestartSec = 10;
      PrivateTmp = true;
      NoNewPrivileges = true;
    };
  };
in
{
  systemd.services = lib.mapAttrs' unit sites;

  um690.tailnetServe.tcp = lib.mapAttrs'
    (_: site: lib.nameValuePair (toString site.port) "tcp://127.0.0.1:${toString site.port}")
    sites;
}
