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
  # At its login screen GDM suspends an idle machine after 15 minutes, on mains
  # too. After a reboot nobody is logged in yet, so a machine that is worked on
  # over ssh goes to sleep: um690 did for five hours on 2026-12-27, and
  # lenovo-p14s the same day. Suspend while logged in is not affected.
  services.displayManager.gdm.autoSuspend = false;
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
  # cupsd 2.4.20 means to leave symlinked config files alone, but its fallback
  # open() follows the link, so it tries to chown the target and fails: three
  # "Unable to change ownership ... Bad file descriptor" errors at every start,
  # because NixOS links /etc/cups and both config files. Upstream has the same
  # code (2026-12). Once that line changes, this build fails: drop the override.
  services.printing.package = pkgs.cups.overrideAttrs (old: {
    postPatch = (old.postPatch or "") + ''
      substituteInPlace scheduler/conf.c \
        --replace-fail 'fd = open(filename, O_PATH);' 'fd = open(filename, O_PATH | O_NOFOLLOW);'
    '';
  });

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
    waybar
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
    # X11 programs (under XWayland) look for a cursor theme called "default",
    # which nothing here provides, and then draw the built-in X cursors. Naming
    # the installed theme fixes that; Sway's bar and nag read this too.
    XCURSOR_THEME = "Adwaita";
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
