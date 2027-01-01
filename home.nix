{ config, pkgs, inputs, ... }:

{
  imports = [ ./mime.nix ];

  # AUTO GENERATED
  # Let Home Manager install and manage itself.
  programs.home-manager.enable = true;

  # Home Manager needs a bit of information about you and the
  # paths it should manage.
  home.username = "artem";
  home.homeDirectory = "/home/artem";

  # This value determines the Home Manager release that your
  # configuration is compatible with. This helps avoid breakage
  # when a new Home Manager release introduces backwards
  # incompatible changes.
  #
  # You can update Home Manager without changing this value. See
  # the Home Manager release notes for a list of state version
  # changes in each release.
  home.stateVersion = "21.03";
  # ENF OF AUTO GENERATED

  #home.packages = with pkgs; [ ];

  home.file.".ghci".source = ./.ghci;

  # vscode
  # programs.vscode = {
  #   enable = true;
  #   extensions = with pkgs.vscode-extensions; [
  #     dracula-theme.theme-dracula
  #     vscodevim.vim
  #     yzhang.markdown-all-in-one
  #   ] ++ pkgs.vscode-utils.extensionsFromVscodeMarketplace [
  #     {
  #       name = "language-julia";
  #       publisher = "julialang";
  #       version = "1.45.1";
  #       sha256 = "PC+f3mEaiHMYvS5nUmB8e4596Cx2PCBfxKbrE8tFLa4=";
  #       #         1hp6gjh4xp2m1xlm1jsdzxw9d8frkiidhph6nvl24d0h8z34w49g
  #     }
  #   ];
  # };

  # foot
  programs.foot = {
    enable = true;
    server.enable = true;
    settings = {
      main = {
        shell = "fish";
        font = "monospace:size=12";
        # initial-color-theme = "light";
      };
      scrollback = {
        lines = "50000";
      };
      # Colors: default is dark. To switch:
      # > pkill -USR1 foot # dark
      # > pkill -USR2 foot # light
      colors-light = {
        alpha = "0.9";
        # Solarized light
        background = "fdf6e3";
        foreground = "657b83";
        regular0 = "eee8d5";
        regular1 = "dc322f";
        regular2 = "859900";
        regular3 = "b58900";
        regular4 = "268bd2";
        regular5 = "d33682";
        regular6 = "2aa198";
        regular7 = "073642";
        bright0 = "cb4b16";
        bright1 = "fdf6e3";
        bright2 = "93a1a1";
        bright3 = "839496";
        bright4 = "657b83";
        bright5 = "6c71c4";
        bright6 = "586e75";
        bright7 = "002b36";
      };
      colors-dark = {
        alpha = "0.9";
        # Dracula
        background="282a36";
        foreground="f8f8f2";
        regular0="21222c";
        regular1="ff5555";
        regular2="50fa7b";
        regular3="f1fa8c";
        regular4="bd93f9";
        regular5="ff79c6";
        regular6="8be9fd";
        regular7="f8f8f2";
        bright0="6272a4";
        bright1="ff6e6e";
        bright2="69ff94";
        bright3="ffffa5";
        bright4="d6acff";
        bright5="ff92df";
        bright6="a4ffff";
        bright7="ffffff";
        # Solarized dark
        # foreground = "839496";
        # background = "002B36";
        # regular0 = "171421";
        # regular1 = "C01C28";
        # regular2 = "26A269";
        # regular3 = "A2734C";
        # regular4 = "12488B";
        # regular5 = "A347BA";
        # regular6 = "2AA1B3";
        # regular7 = "D0CFCC";
        # bright0  = "5E5C64";
        # bright1  = "F66151";
        # bright2  = "33D17A";
        # bright3  = "E9AD0C";
        # bright4  = "2A7BDE";
        # bright5  = "C061CB";
        # bright6  = "33C7DE";
        # bright7  = "FFFFFF";
      };
    };
  };

  # emacs
  #
  # Doom Emacs built by nix-doom-emacs-unstraightened (flake input; its
  # home-manager module is imported in flake.nix). The module installs `emacs`
  # and `emacsclient` itself and sets services.emacs.package, so programs.emacs
  # has to stay off -- both would put an `emacs` into the profile and collide.
  #
  # ./doom.d is baked into the store rather than symlinked to ~/.config/doom,
  # so a config edit takes a rebuild plus an Emacs restart; `doom sync` and
  # `doom/reload` no longer apply. vterm and pdf-tools used to be added here by
  # hand: Doom's :term and :tools pdf modules pull them now, with their native
  # halves (ghostel's module, libvterm, epdfinfo) built by Nix.
  services.emacs.enable = true;
  # Start with the desktop rather than at boot, so that Emacs and its terminals
  # get the desktop's environment (sway/config hands it to systemd first). On a
  # text console or over SSH with nobody at the desktop, use `emacs -nw`.
  services.emacs.startWithUserSession = "graphical";
  systemd.user.services.emacs.Service = {
    # Stopping Emacs signals Emacs alone, not everything in its cgroup. Claude's
    # background-session daemon is started by a Claude session in an Emacs
    # terminal and so lands in this cgroup; the default control-group mode
    # killed it, and every background session with it, on each Emacs restart.
    # Emacs still takes its shells down: they hang up when it closes their
    # terminals.
    KillMode = "process";
    # A pgtk Emacs exits (status 1) when its Wayland display goes, so the end of
    # the desktop session ends Emacs, and the module's Restart=on-failure used
    # to start a new one at once. On the 2026-11-18 reboot that new Emacs then
    # ignored the stop and held the reboot for the full 90 s. A reboot reaches
    # this service a few seconds after the desktop goes, so the pause lets it
    # cancel the restart, as does the end of the desktop session; the timeout
    # cuts short any stop that hangs anyway.
    RestartSec = "15s";
    TimeoutStopSec = "15s";
  };
  # A daemon that cannot start was restarted for good: on 2026-12-06, after a
  # crash, Emacs was reopened from the desktop and held the server, and the
  # service failed 58 times in 20 minutes ("Unable to start the daemon"), each
  # try loading Doom and the Copilot server and spinning the fan up. Three
  # failures in five minutes now leave it stopped.
  systemd.user.services.emacs.Unit = {
    StartLimitIntervalSec = 300;
    StartLimitBurst = 3;
  };
  programs.doom-emacs = {
    enable = true;
    doomDir = ./doom.d;
    emacs = pkgs.emacs-pgtk;
    # Fetch pinned packages as GitHub tarballs instead of full-history git
    # clones. That matters for pyret, whose mode lives in the ~650M pyret-lang
    # monorepo, and it sidesteps the "Cannot find Git revision" fetchGit
    # failures upstream reports on Nix newer than 2.18.
    experimentalFetchTree = true;
    # tree-sitter grammars: C and C++ for the modes doom.d/config.el picks, the
    # rest for Doom's (javascript +tree-sitter), which also takes .js and .tsx
    extraPackages = epkgs: [
      (epkgs.treesit-grammars.with-grammars (g: [
        g.tree-sitter-c
        g.tree-sitter-cpp
        g.tree-sitter-typescript
        g.tree-sitter-tsx
        g.tree-sitter-javascript
        g.tree-sitter-jsdoc
      ]))
    ];
    # Programs on Emacs's own PATH: the first three are the module's default,
    # the rest `doom doctor` asked for. SPC c f runs nixfmt on Nix and prettier on
    # HTML, CSS, JavaScript and TypeScript; shellcheck marks mistakes in shell
    # scripts; dot draws org-roam's graph.
    extraBinPackages = [
      config.programs.ripgrep.package
      config.programs.git.package
      config.programs.fd.package
      pkgs.nixfmt
      pkgs.prettier
      pkgs.shellcheck
      pkgs.graphviz-nox
    ];
    # copilot.el now ships its own copilot-chat.el, and so does the separate
    # copilot-chat package (chep) that packages.el pulls in. Both
    # `(provide 'copilot-chat)`, so whichever sits first on load-path is the
    # only one that can ever load. Under straight.el that was chep's, which is
    # what the `SPC l` bindings in config.el call into; here copilot's would
    # win and break them (copilot-chat-add-current-buffer lives in chep's
    # copilot-chat-command.el, which requires chep's copilot-chat). The fix has
    # to be here: Unstraightened ignores a recipe's :files for packages that
    # emacs-overlay already provides.
    emacsPackageOverrides = eself: esuper: {
      copilot = esuper.copilot.overrideAttrs (old: {
        files = ''(:defaults "dist" (:exclude "copilot-chat.el"))'';
      });
    };
  };

  # Dropbox
  # defunct as of end of 2023
  # services.dropbox.enable = true;

  # My Sway config
  xdg.configFile."sway/config".source = ./sway/config;
  xdg.configFile.waybar.source = ./waybar;

  # bat
  programs.bat = {
    enable = true;
    config.theme = "Dracula";
  };

  programs.tmux = {
    enable = true;
    shortcut = "a";
  };

  # Fish
  programs.fish = {
    enable = true;
    shellInit = ''
      starship init fish | source
      fish_vi_key_bindings
      set GPG_TTY (tty)
      set SSH_AUTH_SOCK (gpgconf --list-dirs agent-ssh-socket)
      gpg-connect-agent updatestartuptty /bye >/dev/null
    '';
    shellAliases = {
      mkdir  = "mkdir -p";
      l      = "exa";
      l1     = "exa -1";
      ll     = "exa -l";
      ".."   = "cd ..";
      "..."  = "cd ../..";
      "...." = "cd ../../..";
      b      = "bat";
      c      = "clear";
      d      = "docker";
      g      = "git";
      j      = "julia";
      m      = "make";
      n      = "nix";
      p      = "ssh prl-julia";
      t      = "theme.sh --dark";
    };
    functions = {
      fish_greeting = {
        description = "Greeting to show when starting a fish shell";
        body = "";
      };
      mkcd = {
        description = "Make a directory tree and enter it";
        body = "mkdir -p $argv[1]; and cd $argv[1]";
      };
      cd = {
        description = "cd and ll (list files)";
        body = ''
            if count $argv > /dev/null
              builtin cd "$argv"; and ll
            else
              builtin cd ~
            end
        '';
      };
      cdc = {
        description = "cd and clear screen";
        body = "cd \"$argv\"; and clear";
      };
    };
  };

  # delta makes terminal diffs prettier
  programs.delta = {
    enable = true;
    options = {
      navigate = true;
      line-numbers = true;
      side-by-side = true;
      theme = "GitHub";
    };
  };

  # Git
  programs.git = {
    enable = true;
    signing = {
      key = "A31C1BFA09B1F47D";
      format = "openpgp";
      signByDefault = true;
    };
    settings = {
      user = {
        name  = "Artem Pelenitsyn";
        email = "a.pelenitsyn@gmail.com";
      };
      branch = { autosetuprebase = "always"; };
      # autosetuprebase only marks branches as they are set up; this covers the rest.
      pull   = { rebase = true; };
      core   = { editor = "vi"; };
      merge  = { conflictstyle = "diff3"; };
      diff   = { colorMoved = "default"; }; github = { user = "ulysses4ever"; };
      init   = { defaultBranch = "main"; };
      blame  = { ignoreRevsFile = ".git-blame-ignore-revs"; };
      # gh clones and creates over https, and an https remote never reaches the
      # ssh keys gpg-agent serves — push then falls through to an askpass prompt
      # and hangs. Rewrite GitHub https URLs to ssh so a repo authenticates the
      # same way no matter how it was cloned.
      url    = { "git@github.com:" = { insteadOf = "https://github.com/"; }; };
      alias  = {
        aa   = "add --all";
        cam  = "commit -am";
        cn   = "commit --amend";
        cnn  = "commit --amend --no-edit";
        cann = "commit -a --amend --no-edit";
        c    = "clone";
        co   = "checkout";
        df   = "diff -w --color-words=.";
        hist = "log --pretty=format:\"%h %ad | %s%d [%an]\" --graph --date=short";
        l    = "log";
        l1   = "log --oneline";
        lgb  = "log --graph --pretty=oneline --abbrev-commit --branches";
        ph   = "push";
        pl   = "pull";
        rh   = "reset --hard";
        s    = "status";
        st   = "stash";
        stp  = "stash pop";
        sta  = "stash apply";
      };
    };
  };

  programs.gh = {
    enable = true;
    settings = {
      # Was https, which is how this machine ended up with repos whose remotes
      # never reach the ssh keys gpg-agent serves. Pairs with the url rewrite
      # above so both new clones and existing https remotes go over ssh.
      git_protocol = "ssh";
      prompt = "enabled";
      prefer_editor_prompt = "disabled";
      aliases = { co = "pr checkout"; };
    };
  };

  # Nix-index is necessary so that command-not-found doesn't freak out
  programs.nix-index = {
    enable = true;
    enableBashIntegration = true;
    enableFishIntegration = true;
  };

 # NEOVIM CONFIG
 programs.neovim = {
	  enable = true;
	  extraConfig = ''
      colorscheme doom-one
      set colorcolumn=90
      let g:context_nvim_no_redraw = 1
      set mouse=a
      set number                              " Turn on line numbers
      set termguicolors
      nnoremap <ESC> :noh<CR><CR>              " Hit Enter to clear search highlight

      set textwidth=90
      set spell spelllang=en_us
      set complete+=kspell
      set iskeyword-=_
      " let g:doom_one_terminal_colors = v:true

      " Moves according to visible lines, not \n's
      noremap <silent> k gk
      noremap <silent> j gj
      noremap <silent> 0 g0
      noremap <silent> $ g$

      " set leader key
      let g:mapleader = "\<Space>"
      :map <Leader>fs :w<CR>
      :set wrap linebreak nolist

      syntax enable                           " Enables syntax highlighing
      filetype plugin on
      set hidden                              " Required to keep multiple buffers open multiple buffers
      "set nowrap                              " Display long lines as just one line
      set encoding=utf-8                      " The encoding displayed
      set pumheight=10                        " Makes popup menu smaller
      set fileencoding=utf-8                  " The encoding written to file
      set ruler              			            " Show the cursor position all the time
      set cmdheight=2                         " More space for displaying messages
      set splitbelow                          " Horizontal splits will automatically be below
      set splitright                          " Vertical splits will automatically be to the right
      set t_Co=256                            " Support 256 colors
      set conceallevel=0                      " So that I can see `` in markdown files
      set tabstop=2                           " Insert 2 spaces for a tab
      set shiftwidth=2                        " Change the number of space characters inserted for indentation
      set smarttab                            " Makes tabbing smarter will realize you have 2 vs 4
      set expandtab                           " Converts tabs to spaces
      set smartindent                         " Makes indenting smart
      set autoindent                          " Good auto indent
      set laststatus=0                        " Always display the status line
      set cursorline                          " Enable highlighting of the current line
      set showtabline=2                       " Always show tabs
      set noshowmode                          " We don't need to see things like -- INSERT -- anymore
      set nobackup                            " This is recommended by coc
      set nowritebackup                       " This is recommended by coc
      set updatetime=300                      " Faster completion
      set timeoutlen=500                      " By default timeoutlen is 1000 ms
      set formatoptions-=cro                  " Stop newline continution of comments
      set clipboard=unnamedplus               " Copy paste between vim and everything else
      "set autochdir                           " Your working directory will always be the same as your working directory

      au! BufWritePost $MYVIMRC source %      " auto source when writing to init.vm alternatively you can run :source $MYVIMRC

      " You can't stop me
      cmap w!! w !sudo tee %

      " ############################
      "
      " Key mappings
      "
      " ############################

      " Better nav for omnicomplete
      inoremap <expr> <c-j> ("\<C-n>")
      inoremap <expr> <c-k> ("\<C-p>")

      " Use alt + hjkl to resize windows
      nnoremap <M-j>    :resize -2<CR>
      nnoremap <M-k>    :resize +2<CR>
      nnoremap <M-h>    :vertical resize -2<CR>
      nnoremap <M-l>    :vertical resize +2<CR>

      " I hate escape more than anything else
      inoremap jk <Esc>
      inoremap kj <Esc>

      " TAB in general mode will move to text buffer
      nnoremap <TAB> :bnext<CR>
      " SHIFT-TAB will go back
      nnoremap <S-TAB> :bprevious<CR>

      " Alternate way to save
      nnoremap <C-s> :w<CR>
      " Alternate way to quit
      nnoremap <C-Q> :wq!<CR>
      " Use control-c instead of escape
      nnoremap <C-c> <Esc>
      " <TAB>: completion.
      " inoremap <expr><TAB> pumvisible() ? "\<C-n>" : "\<TAB>"

      " Better tabbing
      vnoremap < <gv
      vnoremap > >gv

      " Better window navigation
      nnoremap <Leader>ws <C-w>s
      nnoremap <Leader>wv <C-w>v

      nnoremap <Leader>ww <C-w>w
      nnoremap <Leader>wc <C-w>d
      nnoremap <Leader>wo <C-w>o

      nnoremap <Leader>wh <C-w>h
      nnoremap <Leader>wj <C-w>j
      nnoremap <Leader>wk <C-w>k
      nnoremap <Leader>wl <C-w>l

      nnoremap <Leader>wH <C-w>H
      nnoremap <Leader>wJ <C-w>J
      nnoremap <Leader>wK <C-w>K
      nnoremap <Leader>wL <C-w>L

      nnoremap <C-h> <C-w>h
      nnoremap <C-j> <C-w>j
      nnoremap <C-k> <C-w>k
      nnoremap <C-l> <C-w>l

      nnoremap <Leader>o o<Esc>^Da
      nnoremap <Leader>O O<Esc>^Da

      " Find files
      nnoremap <leader>ff <cmd>lua Snacks.picker.files()<cr>
      nnoremap <leader>. <cmd>lua Snacks.picker.files()<cr>

      " Live grep / Find words
      nnoremap <leader>fg <cmd>lua Snacks.picker.grep()<cr>
      nnoremap <leader>/ <cmd>lua Snacks.picker.grep()<cr>

      " Resume last picker search
      nnoremap <leader>fu <cmd>lua Snacks.picker.resume()<cr>

      " Global history of opened files
      nnoremap <leader>fr <cmd>lua Snacks.picker.recent()<cr>
    '';
	  plugins = with pkgs.vimPlugins; let
      doom-one = pkgs.vimUtils.buildVimPlugin {
        name = "doom-one";
        src = pkgs.fetchFromGitHub {
          owner = "romgrk";
          repo = "doom-one.vim";
          rev = "1f37d52bbafb54e1b0f82dae5fb6d36eef57435f";
          sha256 = "1wabbh85pb48mvsxr6f3b0rpim73sqa5nnq0glh285w9hrmapngc";
        };
      };
       context-vim = pkgs.vimUtils.buildVimPlugin {
        name = "context-vim";
        src = pkgs.fetchFromGitHub {
          owner = "wellle";
          repo = "context.vim";
          rev = "e38496f1eb5bb52b1022e5c1f694e9be61c3714c";
          sha256 = "1iy614py9qz4rwk9p4pr1ci0m1lvxil0xiv3ymqzhqrw5l55n346";
        };
      };
    in [
      #context-vim
      editorconfig-vim
      awesome-vim-colorschemes
      doom-one
      vim-surround vim-repeat
      vim-easymotion
      vim-sneak
      #vim-numbertoggle
      coc-nvim coc-git coc-highlight coc-vimtex coc-yaml coc-html coc-json # auto completion
      vim-airline
      vim-nix
      vimtex
      julia-vim
      csv-vim
      neotest
      snacks-nvim
    ]; # Only loaded if programs.neovim.extraConfig is set
    viAlias = true;
    vimAlias = true;
    vimdiffAlias = true;
  };
  programs.neovim.withRuby = false;
  programs.neovim.withPython3 = false;
  # END OF NEOVIM CONFIG

}
