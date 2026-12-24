{ config, lib, pkgs, ... }:

{

  hardware.graphics.enable = true;

  # Enable the X11 windowing system.
  services.xserver = {
    enable = true;

    # Configure keymap in X11
    xkb = {
      layout = "us,ru";
      variant = "";
    };
  };
    # Enable the GNOME Desktop Environment.
  services.displayManager.gdm.enable = true;
  services.desktopManager.gnome  = {
    enable = true;
    extraGSettingsOverrides = ''
      [ org/gnome/desktop/peripherals/mouse ]
      natural-scroll=true

      [org.gnome.desktop.peripherals.touchpad]
      tap-to-click=true
      click-method='default'

      [org/gnome/shell]
      disable-user-extensions=false
      '';
    };
  programs.dconf.enable = true; # many gnome programs need this
  services.gvfs.enable = true;

  # Enable CUPS to print documents.
  services.printing.enable = true;

  # Enable sound with pipewire.
  services.pulseaudio.enable = false;
  security.rtkit.enable = true;
  services.pipewire = {
    enable = true;
    alsa.enable = true;
    alsa.support32Bit = true;
    pulse.enable = true;
    # If you want to use JACK applications, uncomment this
    #jack.enable = true;

    # use the example session manager (no others are packaged yet so this is enabled by default,
    # no need to redefine it in your config for now)
    #media-session.enable = true;
  };

  # Sway window manager (https://nixos.wiki/wiki/Sway)
  programs.sway = {
    enable = true;
    wrapperFeatures.gtk = true;
    # GDM starts sway with the PAM environment, which environment.localBinInPath never
    # reaches (it only edits shell init), so bemenu-run couldn't see ~/.local/bin.
    extraSessionCommands = ''
      export PATH="$HOME/.local/bin:$PATH"
    '';
  };
  services.gnome.gnome-keyring.enable = true;
  environment.systemPackages = with pkgs; [
    # sway
    grim slurp # screenshot functionality
    wl-clipboard # wl-copy and wl-paste for copy/paste from stdin / stdout
    mako # notification system developed by swaywm maintainer
    # waybar 0.16.0, built against 26.05's libraries (6M; unstable's pulls
    # 98M). It fixes three crashes or breakages 0.15.0 has: on output hotplug,
    # sway/language touched GTK from its IPC thread and segfaulted (#3702) and
    # sway/workspaces took a workspace event for its subscribe reply and
    # disabled itself; and the pulseaudio backend aborted when the sound server
    # restarted, as on a rebuild. 0.16.0 makes WWAN (ModemManager) required and
    # wants libcava >= 1.0, newer than 26.05's; the bar uses neither.
    (waybar.overrideAttrs (old:
      assert lib.assertMsg (old.version == "0.15.0")
        "nixpkgs' waybar is now ${old.version}: drop this override if it is >= 0.16.0";
      {
      version = "0.16.0";
      src = fetchFromGitHub {
        owner = "Alexays";
        repo = "Waybar";
        rev = "0.16.0";
        hash = "sha256-mHBaRnquV9tSt8FuaAU9/HG7B8gditQX6p3NgwiLmMY=";
      };
      patches = [ ];
      mesonFlags = (old.mesonFlags or [ ]) ++ [ "-Dwwan=disabled" "-Dcava=disabled" ];
    }))
    wlsunset
    theme-sh
    brillo
    bemenu dmenu-wayland wofi
    swaylock swaykbdd swayidle
    wdisplays
    adwaita-icon-theme
    # MS Teams: Microsoft ships no Linux client (nixpkgs' `teams` is macOS-only),
    # so this is the community Electron wrapper around the Teams web app.
    teams-for-linux
    xournalpp
    pandoc
  ];
  # Hopefully helps to screen-share under Wayland
  xdg = {
    portal = {
      enable = true;
      extraPortals = with pkgs; [
        xdg-desktop-portal-wlr
        #xdg-desktop-portal-gtk
      ];
      #gtkUsePortal = true;
    };
  };
  environment.sessionVariables = {
    NIXOS_OZONE_WL = "1";
    MOZ_ENABLE_WAYLAND = "1";
    # Java AWT assumes a reparenting WM unless told otherwise. Sway isn't one,
    # so Swing apps (NetBeans) map a window and then never paint it — you get a
    # blank rectangle. Applies to XWayland clients; harmless for native ones.
    _JAVA_AWT_WM_NONREPARENTING = "1";
    # winemenubuilder scatters a wine-extension-*.desktop into
    # ~/.local/share/applications for every extension a prefix knows, and lists
    # them in mimeinfo.cache — which is where xdg-mime looks once a default
    # fails to resolve. Those entries outlive the prefix and even wine itself,
    # so a stale one silently becomes the handler. Disable the builder; nothing
    # else in wine depends on it.
    WINEDLLOVERRIDES = "winemenubuilder.exe=d";
  };

  # Some programs need SUID wrappers, can be configured further or are
  # started in user sessions.
  programs.mtr.enable = true;
  programs.gnupg.agent = {
    enable = true;
    enableSSHSupport = true;
    # Something in the desktop stack pulls in pinentry-gnome3, which pops a
    # dialog on DISPLAY :0 — invisible to a terminal or ssh session, so signing
    # there just hangs until it times out. Curses prompts in the tty instead.
    pinentryPackage = pkgs.pinentry-curses;
    # No cache-ttl settings on purpose. The signing key carries no passphrase,
    # so there is nothing for the agent to cache and raising the TTL bought
    # nothing -- the cache lives in the agent's memory and dies with it, so it
    # could never have survived a reboot, which was the actual goal. The same
    # applies to ssh: enableSSHSupport serves that same passphrase-less key.
    # Note pinentry-curses refuses an empty passphrase and silently re-prompts;
    # `gpg --pinentry-mode loopback --passwd <key>` is the way to clear one.
  };

  # Fonts
  fonts = {
    enableDefaultPackages = true;
    packages = with pkgs; [
      # main:
      nerd-fonts.fira-code
      nerd-fonts.ubuntu
      nerd-fonts.symbols-only # "Symbols Nerd Font Mono": the family Emacs' nerd-icons asks for
      fira-code
      ubuntu-classic
      noto-fonts
      roboto roboto-mono
      symbola # Doom Emacs recommends

      # misc:
      corefonts
      libre-franklin
      paratype-pt-mono paratype-pt-serif paratype-pt-sans
      inconsolata hasklig # iosevka
      noto-fonts-color-emoji
      liberation_ttf
      libertine
      fira-code-symbols
      #mplus-outline-fonts
      pkgs.emacs-all-the-icons-fonts
    ];

    fontconfig = {
      defaultFonts = {
        serif =     [ "Noto Serif Regular" ];
        sansSerif = [ "Ubuntu Regular"     ];
        monospace = [ "FiraCode Nerd Font" ];
      };
    };
  };

}
