;;; $DOOMDIR/config.el -*- lexical-binding: t; -*-

;; Place your private configuration here! Remember, you do not need to run 'doom
;; sync' after modifying this file!


;; Some functionality uses this to identify you, e.g. GPG configuration, email
;; clients, file templates and snippets.
(setq user-full-name "Artem Pelenitsyn"
      user-mail-address "a.pelenitsyn@gmail.com")

;; Doom exposes five (optional) variables for controlling fonts in Doom. Here
;; are the three important ones:
;;
;; + `doom-font'
;; + `doom-variable-pitch-font'
;; + `doom-big-font' -- used for `doom-big-font-mode'; use this for
;;   presentations or streaming.
;;
;; They all accept either a font-spec, font string ("Input Mono-12"), or xlfd
;; font string. You generally only need these two:
;; (setq doom-font (font-spec :family "monospace" :size 12 :weight 'semi-light)
;;       doom-variable-pitch-font (font-spec :family "sans" :size 13))
(setq doom-font
        (font-spec :family "FiraCode Nerd Font" :size 15 :weight 'medium)
      doom-symbol-font
        (font-spec :family "FiraCode Nerd Font" :size 15 :weight 'medium)
      doom-variable-pitch-font
        (font-spec :family "Roboto" :size 14))

;; There are two ways to load a theme. Both assume the theme is installed and
;; available. You can either set `doom-theme' or manually load a theme with the
;; `load-theme' function. This is the default:
(setq doom-theme 'doom-one-light)

;; If you use `org' and don't want your org files in the default location below,
;; change `org-directory'. It must be set before org loads!
(setq org-directory "~/Dropbox/Notes")
(setq org-roam-directory "~/Dropbox/Notes/memos")
(setq org-roam-capture-templates
      '(("d" "default" plain "%?"
         :target (file+head "%<%Y-%m-%d>-${slug}.org"
                            "#+title: ${title}\n")
         :unnarrowed t)))

;; This determines the style of line numbers in effect. If set to `nil', line
;; numbers are disabled. For relative line numbers, set this to `relative'.
(setq display-line-numbers-type t)


;; Here are some additional functions/macros that could help you configure Doom:
;;
;; - `load!' for loading external *.el files relative to this one
;; - `use-package!' for configuring packages
;; - `after!' for running code after a package has loaded
;; - `add-load-path!' for adding directories to the `load-path', relative to
;;   this file. Emacs searches the `load-path' when you load packages with
;;   `require' or `use-package'.
;; - `map!' for binding new keys
;;
;; To get information about any of these functions/macros, move the cursor over
;; the highlighted symbol at press 'K' (non-evil users must press 'C-c c k').
;; This will open documentation for it, including demos of how they are used.
;;
;; You can also try 'gd' (or 'C-c c d') to jump to their definition and see how
;; they are implemented.

;; Please, just quit
(setq confirm-kill-emacs nil)

;; SPC SPC lists a project's files afresh each time. Doom caches the list and
;; keeps it on disk with no expiry, and only files opened in Emacs ever join
;; it, so ones that Claude, git or a shell created never showed up. A fresh
;; list takes under 0.1 s in most projects here, half a second in ghc's.
(after! projectile
  (setq projectile-enable-caching nil))

;; Proof General window layout that makes most sense
(customize-set-variable 'proof-three-window-mode-policy 'hybrid)

;; SPC m v for preview latex
(map!
 :map LaTeX-mode-map
 :localleader
 :desc "View" "v" #'TeX-view)

;; LaTeX outlines (imenu, the Ilist sidebar) come from AUCTeX, not texlab.
;; lsp-mode's are a blocking request: while texlab was busy, as after a save,
;; each idle Ilist refresh froze Emacs until its 10 s timeout.
(setq-hook! 'LaTeX-mode-hook lsp-enable-imenu nil)

;; recompile-on-save-mode
(defun compile-on-save-start ()
  (let ((buffer (compilation-find-buffer)))
    (unless (get-buffer-process buffer) 
      (recompile))))

(define-minor-mode compile-on-save-mode
  "Minor mode to automatically call `recompile' whenever the
current buffer is saved. When there is ongoing compilation,
nothing happens."
  :lighter " CoS"
    (if compile-on-save-mode
    (progn  (make-local-variable 'after-save-hook)
        (add-hook 'after-save-hook 'compile-on-save-start nil t))
      (kill-local-variable 'after-save-hook)))

(add-hook! latex-mode compile-on-save-mode)
;; (add-hook! csv-mode csv-align-mode)

;; relative numbers for evil
;; (setq display-line-numbers-type 'relative)

;; Set local leader to comma instead of SPC m (all hail Spacemacs!)
(add-hook! 'org-mode-hook #'+org-init-keybinds-h)
(setq evil-snipe-override-evil-repeat-keys nil)
(setq doom-localleader-key ",")
(setq doom-localleader-alt-key "M-,")

;; Agda mode doesn't auto-load in lagda.md files although it should!
(setq auto-mode-alist
   (append
     '(("\\.agda\\'" . agda2-mode)
       ("\\.lagda.md\\'" . agda2-mode))
     auto-mode-alist))

;; scroll to center when search with / and n
(advice-add 'evil-ex-search-next :after
            (lambda (&rest x) (evil-scroll-line-to-center (line-number-at-pos))))
(advice-add 'evil-ex-search-previous :after
            (lambda (&rest x) (evil-scroll-line-to-center (line-number-at-pos))))

;; Put this bloody 80 chars limit in place!
;; (add-hook 'text-mode-hook 'turn-on-auto-fill)

;; Come to the evil side even in minibuffers
(setq evil-want-minibuffer t)
;; ...starting each one in insert state. Evil's own minibuffer default is
;; buffer-local and set only when evil first enables in the buffer; Emacs
;; reuses a minibuffer and resets its locals, so from the second prompt on
;; (SPC ., M-x) it came up in normal state. Something masked that until the
;; 26.11 upgrade (2026-12-21); evil itself and Emacs 30 behave the same.
(after! evil
  (evil-set-initial-state 'minibuffer-mode 'insert))

;; Sane motions when soft-wrap is on (don't really work)
(use-package-hook! evil
  :pre-init
  (setq evil-respect-visual-line-mode t) ;; sane j and k behavior
  t)
;; another try that actually works (not sure if it breaks some things)
(map! :n "j" #'evil-next-visual-line
      :n "k" #'evil-previous-visual-line
      :n "0" #'evil-beginning-of-visual-line
      :n "$" #'evil-end-of-visual-line)

(map! :n "C-i" "i ESC r" :desc "Insert a character without leaving the normal mode.")

;; too fast completion popup is annoying; Doom's default is 0.24
(after! corfu-auto
  (setq corfu-auto-delay 0.5))

;; saner defaults for evil, thanks to:
;; https://tecosaur.github.io/emacs-config/config.html
(after! evil
  (setq evil-ex-substitute-global t     ; I like my s/../.. to be global by default
        evil-kill-on-visual-paste nil)) ; Don't put overwritten text in the kill ring

; Mark the whole buffer using SPC b w
(map! :leader
      (:prefix "b"
       :desc "Mark the whole buffer" "w" #'mark-whole-buffer))

;; Julia: use our language server
;; (setq lsp-julia-package-dir nil)
;; (after! lsp-julia
;;   (setq lsp-julia-default-environment "~/.julia/environments/v1.7"))
;;; https://github.com/gdkrmr/lsp-julia/issues/23:
(setq lsp-enable-folding t)
;; (setq lsp-folding-range-limit 100)

;; ob-haskell (Org Babel for Haskell) breaks on custom prompts that I put in my .ghci
(after! haskell
        (setopt haskell-process-args-ghci '("-ferror-spans" "-ignore-dot-ghci")))

;; org mode: align tags to the right margin
(after! org
  (setq org-tags-column -100)
)

;; M-x org-download-screenshot: slurp picks an area, grim captures it. Doom only
;; looks for X11 programs.
(after! org-download
  (when (executable-find "grim")
    (setq org-download-screenshot-method "grim -g \"$(slurp)\" %s")))

;; forge authentification
(after! forge
  (setq auth-sources '("~/.authinfo"))
)

;; Moving over camelCase graciously
(global-subword-mode 1)

;; The emoji module turns on global-emojify-mode with the first buffer, and the
;; +github style needs an image set that emojify fetches on first use. Left at
;; its default ('ask) it asks with yes-or-no-p, which in the daemon -- before
;; any frame exists -- waits on a keyboard there isn't and wedges the whole
;; daemon. That surfaced moving to nix-doom-emacs-unstraightened, whose data
;; dir starts out empty. Fetch without asking: a failed download errors out
;; instead of hanging.
(after! emojify
  (setq emojify-download-emojis-p t))

;; jk stopped working suddenly in Spring 2025.
;; Trying to bring it back using the advice how to disable it:
;; https://discourse.doomemacs.org/t/59
(after! evil-escape
  (setq evil-escape-key-sequence "jk"))

;; pyret.el ships no autoload cookies, so its own `auto-mode-alist' entry never
;; fires until the package is loaded.
(use-package! pyret
  :mode ("\\.arr\\'" . pyret-mode)
  :config
  (defun +pyret-run ()
    "Run the current Pyret file's check blocks."
    (interactive)
    (save-buffer)
    ;; pyret drops a .pyret/ cache beside the file and resolves the compiled
    ;; output's requires from it, so it has to run in the file's directory.
    (let ((default-directory (file-name-directory buffer-file-name)))
      (compile (concat "pyret -q --checks all "
                       (shell-quote-argument
                        (file-name-nondirectory buffer-file-name))))))

  (map! :map pyret-mode-map :localleader "r" #'+pyret-run)

  (after! compile
    ;; Locations read `file://ABS/PATH:LINE:COL-LINE:COL', at the start of
    ;; check-result lines and mid-sentence in compile errors, so this cannot
    ;; anchor to the start of a line.
    (add-to-list 'compilation-error-regexp-alist-alist
                 '(pyret "file://\\(.+?\\):\\([0-9]+\\):\\([0-9]+\\)-[0-9]+:[0-9]+"
                         1 2 3))
    (add-to-list 'compilation-error-regexp-alist 'pyret)))

;; Tab accepts Copilot's suggestion when there is one, and otherwise moves through
;; corfu's popup
(use-package! copilot
  :hook (prog-mode . copilot-mode)
  :bind (:map copilot-completion-map
              ("<tab>" . 'copilot-accept-completion)
              ("TAB" . 'copilot-accept-completion)
              ("C-TAB" . 'copilot-accept-completion-by-word)
              ("C-<tab>" . 'copilot-accept-completion-by-word)))

(after! copilot-chat
  ;; Start a chat session
  (map! :leader
        :desc "Copilot Chat"
        "l C" #'copilot-chat)

  ;; Add current buffer as context
  (map! :leader
        :desc "Copilot Chat Add Current Buffer"
        "l a" #'copilot-chat-add-current-buffer)

  ;; Remove current buffer from context
  (map! :leader
        :desc "Copilot Chat Remove Current Buffer"
        "l r" #'copilot-chat-del-current-buffer)

  ;; List and manage context buffers
  (map! :leader
        :desc "Copilot Chat List Context Buffers"
        "l l" #'copilot-chat-list)

  ;; Go to input prompt in the chat buffer
  (map! :leader
        :desc "Copilot Chat Go To Input"
        "l g" #'copilot-chat-goto-input))

;; F9 recompiles, as SPC c C does, without the leader.
(map! "<f9>" #'recompile)

;; remove the pesky -k from the default compile command
(setq compile-command "make")
;; build latex with latexmk into _build directory by default
(add-hook! 'LaTeX-mode-hook :append (lambda ()
            (set (make-local-variable 'compile-command)
                 (format "latexmk -xelatex --output-directory=_build %s" (file-name-nondirectory buffer-file-name)))))

;; Set path to mermaid CLI (adjust the path if mmdc is not in your system's PATH)
(setq ob-mermaid-cli-path "mmdc")
;; Add mermaid to org-babel-load-languages
(org-babel-do-load-languages 'org-babel-load-languages '((mermaid . t)))

;; Outline sidebar (SPC o o): the imenu index that SPC s i shows in a popup,
;; kept in a persistent pane under treemacs' one in the same left column.
(use-package! imenu-list
  :defer t
  :init
  ;; imenu-list-smart-toggle closes the sidebar whenever it shows, so the way
  ;; into it was SPC w h. Here a press moves focus into an open sidebar, and
  ;; only a press from inside it closes it.
  (defun +outline/open-focus-or-close ()
    "Open the outline sidebar; if it is open, focus it; if focused, close it."
    (interactive)
    (require 'imenu-list)
    (let ((window (get-buffer-window imenu-list-buffer-name)))
      (cond ((null window) (imenu-list-minor-mode 1))
            ((eq window (selected-window)) (imenu-list-minor-mode -1))
            (t (select-window window)))))
  (map! :leader :desc "Outline sidebar" "o o" #'+outline/open-focus-or-close)
  :config
  (setq imenu-list-focus-after-activation nil)
  ;; Must come after the package loads: imenu-list installs its own placement
  ;; rule at load time, which splits the frame root window and cannot coexist
  ;; with treemacs' side window. A rule set afterwards takes precedence.
  ;; display-buffer-in-side-window joins treemacs' column below it; drop
  ;; :actions to get a second full-height column instead.
  (set-popup-rule! "^\\*Ilist\\*$"
    :actions '(display-buffer-in-side-window)
    :side 'left :size 35 :height 0.45 :slot 1
    :quit nil :select nil :ttl nil)
  ;; imenu-list's idle refresh is skipped when point is at the same position
  ;; as in the previous buffer, so a freshly opened file keeps the old outline
  ;; until the cursor moves. Refresh on every buffer switch instead.
  (defun +outline-follow-buffer-h (frame)
    (with-current-buffer (window-buffer (frame-selected-window frame))
      (when (and imenu-list-minor-mode
                 (not (minibufferp))
                 (not (derived-mode-p 'imenu-list-major-mode)))
        (ignore-errors (imenu-list-update t)))))
  (add-hook 'window-buffer-change-functions #'+outline-follow-buffer-h)
  ;; A click on an entry acts as RET does there: jumps to it, or folds a +
  ;; heading. In normal state evil's down-mouse-1 drag ate the click; and a
  ;; quick mouse-1 on a button turns into mouse-2, which the button's own
  ;; keymap sends to push-button with the event, which runs the entry's action
  ;; from the wrong window ("Invalid function").
  (defun +outline/mouse-ret (event)
    "Act on the outline entry under the mouse as RET (push-button) does."
    (interactive "e")
    (mouse-set-point event)
    (push-button (point)))
  (map! :map imenu-list-major-mode-map
        :n [mouse-1] #'+outline/mouse-ret
        :n [mouse-2] #'+outline/mouse-ret
        :n [down-mouse-1] #'ignore)
  (add-hook! 'imenu-list-major-mode-hook
    (setq-local mouse-1-click-follows-link nil)))

;; Markdown buffers, .qmd ones too, hide their markup: the **, ` and the like.
;; SPC m t m (or C-c C-x C-m) shows it again in a buffer. The variable is
;; buffer-local, so only setq-default sets it for every buffer.
(setq-default markdown-hide-markup t)

;; *.md opens in plain markdown-mode, which already highlights code blocks in
;; their own language. poly-markdown (pulled in by :lang ess) claims *.md from
;; its autoloads, and claims it again whenever it loads, since quarto-mode and
;; poly-R require it.
(setq auto-mode-alist (rassq-delete-all 'poly-markdown-mode auto-mode-alist))
(after! poly-markdown
  (setq auto-mode-alist (rassq-delete-all 'poly-markdown-mode auto-mode-alist)))

;; Zen mode (SPC t z) blew the font up as the cursor entered code blocks.
;; polymode (pulled in by :lang ess; *.qmd and *.Rmd files use it) gives each
;; code-block language its own indirect buffer and carries the text's face
;; remappings over to it, but not the cookie text-scale uses to find its own
;; entry among them. Zen's text scaling, rerun in each new buffer, then stacked
;; another 1.44x on top instead of replacing it.
(after! polymode-core
  (add-to-list 'polymode-move-these-vars-from-old-buffer
               'text-scale-mode-remapping))

;; In .qmd files, markdown-mode paints a whole code block with
;; markdown-code-face while polymode paints the code with its own faint shade,
;; and a block keeps whichever ran last: the first block of a file came up grey
;; and the rest almost white. Have polymode paint markdown-code-face too.
(after! poly-markdown
  (oset poly-markdown-fenced-code-innermode adjust-face 'markdown-code-face))

;; HTML preview (, p in web-mode and Dired): eww-open-file prompts for a
;; file and lands in Doom's bottom popup. This renders the buffer's file, or
;; the one at point in Dired, in a window to the right, reused on later calls.
;; With C-u, the system browser (Firefox) gets it instead.
(defun +html/preview (&optional external)
  "Render the current buffer's file, or the Dired file at point, in EWW.
With prefix arg EXTERNAL, open it in the system browser instead."
  (interactive "P")
  (let ((file (if (derived-mode-p 'dired-mode)
                  (dired-get-file-for-visit)
                (or buffer-file-name (user-error "Buffer is not visiting a file")))))
    (when (and buffer-file-name (buffer-modified-p))
      (save-buffer))
    (if external
        (browse-url-of-file file)
      ;; The overriding action outranks display-buffer-alist, popup rules too.
      (let ((display-buffer-overriding-action
             '((display-buffer-reuse-window display-buffer-in-direction)
               (direction . right))))
        (eww-open-file file)))))
(after! web-mode
  (map! :map web-mode-map :localleader :desc "Preview" "p" #'+html/preview))
(after! dired
  (map! :map dired-mode-map :localleader :desc "Preview HTML" "p" #'+html/preview))

;; y in a PDF failed with (invalid-function pdf-view-assert-active-region): Nix
;; compiles evil-collection without pdf-tools, so that pdf-tools macro got
;; compiled as a function call. Evaluating the source's defun, once pdf-tools
;; is loaded, expands it. (Reloading the whole .el instead re-provided the
;; feature, re-ran this block until "Recursive load", and lost the PDF keys.)
(after! evil-collection-pdf
  (with-temp-buffer
    (insert-file-contents
     (concat (file-name-sans-extension
              (symbol-file 'evil-collection-pdf-yank))
             ".el"))
    (goto-char (point-min))
    (re-search-forward "^(defun evil-collection-pdf-yank")
    (goto-char (match-beginning 0))
    (eval (read (current-buffer)) t)))

;; Selecting text in a PDF with the mouse must not start evil's visual state,
;; where y is evil-yank and never sees the PDF's selection. evil-collection sees
;; to that when evil turns on in the buffer, but evil is on before the PDF mode
;; is, and since Emacs 31 a new major mode no longer turns it off and on again.
(add-hook! 'pdf-view-mode-hook
  (defun +pdf-no-visual-state-h ()
    (remove-hook 'activate-mark-hook #'evil-visual-activate-hook t)))

;; C-j and C-k flip PDF pages, as PgDn and PgUp do. Nothing in pdf-view
;; claims them, so they fell through to newline and kill-line.
(map! :after pdf-view :map pdf-view-mode-map
      :n "C-j" #'pdf-view-next-page-command
      :n "C-k" #'pdf-view-previous-page-command)

;; Walking from A down to A/B/C/D left a buffer behind for A, A/B and A/B/C.
;; Entering a directory, or going up, now replaces the Dired buffer instead.
(setq dired-kill-when-opening-new-dired-buffer t)

;; Magit diffs soft-wrap long lines. Doom's word-wrap only reaches text-mode
;; buffers, and magit's aren't. magit-diff-mode covers revisions and stashes.
(add-hook! '(magit-diff-mode-hook magit-status-mode-hook) #'visual-line-mode)

;; C and C++ use the tree-sitter modes, with grammars from home.nix. Emacs 30's
;; cc-mode registers c-mode -> c-ts-mode remaps together with entries that keep
;; them off, and Doom's :lang cc deletes those entries, so the switch used to
;; happen only once cc-mode had loaded, grammar or not: later .c files and the
;; ```c blocks of .qmd files got c-ts-mode, and with no grammar, no highlighting.
;; Remapping from the start gives every C buffer the same mode.
(dolist (remap '((c-mode . c-ts-mode)
                 (c++-mode . c++-ts-mode)
                 (c-or-c++-mode . c-or-c++-ts-mode)))
  (add-to-list 'major-mode-remap-alist remap))

;; K&R at 4 columns plus indented case labels: Doom's cc-mode "doom" style.
;; c-ts-mode--simple-indent-rules is internal to c-ts-mode: when a new Emacs
;; renames it, as 31 did, C files open with an error and nothing indents them.
(defun +c-ts-doom-indent-style ()
  (let ((lang (if (derived-mode-p 'c++-ts-mode) 'cpp 'c)))
    `((,lang
       ((node-is "case") parent-bol c-ts-indent-offset)
       ,@(alist-get lang (c-ts-mode--simple-indent-rules lang 'k&r))))))
(setq c-ts-indent-offset 4
      c-ts-mode-indent-style #'+c-ts-doom-indent-style)

;; A new window from emacsclient shows the main workspace. Doom gives each one
;; after the first a workspace of its own, #1 and so on. persp-mode restores
;; main's layout there, but then the server asks it for a buffer to show, and it
;; names the last file opened in any workspace. Name the buffer already shown or,
;; if the layout's own was killed since, the one that main used last.
(defun +workspaces-name-own-buffer (frame)
  (let ((workspace (get-frame-persp frame)))
    (setq persp-special-last-buffer
          (or (seq-find (lambda (buffer) (persp-contain-buffer-p buffer workspace))
                        (cons (window-buffer (frame-selected-window frame))
                              (buffer-list)))
              (doom-fallback-buffer)))))
(after! persp-mode
  (setq persp-emacsclient-init-frame-behaviour-override +workspaces-main)
  ;; late, so after `persp-init-new-frame'
  (add-hook 'after-make-frame-functions #'+workspaces-name-own-buffer 90)
  ;; The server deletes a closing window itself while the hooks for that still
  ;; run, so persp-mode hears of it again once it is gone, and reports an error.
  (advice-add 'persp-delete-frame :before-while #'frame-live-p))

;; Claude Code sessions run in Claude's background daemon, and terminal buffers
;; only show them, through `claude attach': closing one or restarting Emacs
;; leaves a session running, and after a reboot attaching wakes it. SPC j n
;; starts a session that way, asking for a workspace, a folder and a name. ← in
;; a session Claude runs in the terminal itself moves it there as well, and ← in
;; any session leads to Claude's agent view, `claude agents', where another one
;; can be picked for the same terminal; the terminal's title then names it. Once
;; a minute, the sessions are recorded, each with the buffer showing it, if one
;; does, and that buffer's workspaces, and the buffers are named *term*cc*NAME,
;; whichever terminal they run in: new ones open in ghostel where Doom has it,
;; and else in vterm. A session that stops while Emacs runs was ended on purpose
;; and leaves the record; one that an Emacs restart or a reboot killed stays in
;; it. SPC j a reopens the buffers, in their workspaces, and restarts what the
;; record has that isn't running, in the background. It follows a conversation
;; that went on in another session, as a busy one does when its terminal hangs
;; up, and it never starts a conversation twice. SPC j j picks one of the
;; buffers and shows it in its workspace. SPC j r revives a session that no
;; buffer shows, such as one that Claude put to sleep, as it does after 8 idle
;; hours, asking for a workspace and a name.
(defvar +claude-program "claude")
(defvar +claude-terminal (if (modulep! :term ghostel) 'ghostel 'vterm)
  "The terminal new Claude buffers open in: `ghostel' or `vterm'.")
(defvar +claude-new-session-args
  '("--model" "opus" "--effort" "xhigh" "--remote-control") ; opus: the latest one
  "Flags for a session started with `+claude/new-session'.")
(defvar +claude-dir "~/.claude"
  "Claude's state: transcripts in projects/, a file per running Claude in sessions/.")
;; next to Doom's own state; the profile dir is doom-data-dir unless Doom runs
;; under a profile, as nix-doom-emacs-unstraightened does
(defvar +claude-sessions-file
  (file-name-concat doom-profile-data-dir "claude-sessions.eld"))
(defvar +claude--seen nil "Ids of the sessions seen running in this Emacs.")
(defvar +claude--shown nil "Ids of the sessions seen in a terminal buffer in this Emacs.")
(defvar +claude--missing nil "Ids seen before that weren't running at the last check.")
(defvar +claude--reopened nil
  "What SPC j a reopened in this Emacs, as (ID . BUFFER-OR-TIME), so a second
press can't reopen it again: while its buffer lives, or for two minutes after a
respawn, before Claude lists it as running.")
(defvar +claude--timer nil)
(defvar-local +claude--title nil
  "The title last given to this vterm buffer; ghostel keeps its own.")
(defvar-local +claude--showing nil
  "Id of the background session this buffer was last seen to show.")

;; vterm drops the title unless it is to name the buffer (`vterm-buffer-name-string')
(defun +claude--note-title (title)
  (setq +claude--title title))
(advice-add 'vterm--set-title :before #'+claude--note-title)

;; --all adds the background sessions that aren't running: stopped or done
(defconst +claude--agents-command "exec \"$0\" agents --json --all 2>/dev/null")

(defun +claude--parse-agents (buffer)
  "The sessions listed in BUFFER, or `:failed' if it holds no listing."
  (with-current-buffer buffer
    (goto-char (point-min))
    (condition-case nil
        ;; a null pid must read as no process, not as the true-ish :null
        (json-parse-buffer :object-type 'plist :array-type 'list
                           :null-object nil :false-object nil)
      (error :failed))))

(defun +claude--agents ()
  "The Claude sessions, as `claude agents --json --all' lists them."
  (with-temp-buffer
    (let ((sessions (if (zerop (call-process "sh" nil t nil "-c"
                                             +claude--agents-command +claude-program))
                        (+claude--parse-agents (current-buffer))
                      :failed)))
      (when (eq sessions :failed)
        (user-error "Couldn't list the Claude sessions"))
      sessions)))

(defun +claude--agents-async (callback)
  "Call CALLBACK with what `+claude--agents' returns, without blocking.
A failed listing skips the call, so it can't pass for no sessions running."
  (let ((buffer (generate-new-buffer " *claude-agents*")))
    (make-process
     :name "claude-agents" :buffer buffer :noquery t :connection-type 'pipe
     :command (list "sh" "-c" +claude--agents-command +claude-program)
     :sentinel (lambda (process _event)
                 (unless (process-live-p process)
                   (unwind-protect
                       (let ((sessions (if (zerop (process-exit-status process))
                                           (+claude--parse-agents buffer)
                                         :failed)))
                         (unless (eq sessions :failed)
                           (funcall callback sessions)))
                     (kill-buffer buffer)))))))

(defun +claude--children (pid)
  "The processes that process PID started."
  (cl-loop for file in (file-expand-wildcards (format "/proc/%d/task/*/children" pid))
           nconc (mapcar #'string-to-number
                         (split-string (with-temp-buffer
                                         (ignore-errors (insert-file-contents-literally file))
                                         (buffer-string))))))

(defun +claude--argv (pid)
  "The command line of the Claude that process PID runs, if it runs one."
  (let ((argv (with-temp-buffer
                (ignore-errors
                  (insert-file-contents-literally (format "/proc/%d/cmdline" pid)))
                (split-string (buffer-string) "\0" t))))
    ;; Nix calls a wrapped program .claude-wrapped, and adds a _ each time it
    ;; wraps it again
    (cl-member-if (lambda (arg)
                    (string-match-p "\\`\\(?:claude\\|\\.claude-wrapped_*\\)\\'"
                                    (file-name-nondirectory arg)))
                  argv)))

(defun +claude--terminal-pid (buffer)
  "The process that the terminal in BUFFER runs, its shell, if BUFFER has one."
  (pcase (buffer-local-value 'major-mode buffer)
    ('vterm-mode (when-let* ((shell (get-buffer-process buffer)))
                   (process-id shell)))
    ;; Emacs's own process there is a pipe to ghostel's module, without a pid
    ('ghostel-mode (and (process-live-p (buffer-local-value 'ghostel--process buffer))
                        (buffer-local-value 'ghostel--pid buffer)))))

(defun +claude--terminal-processes ()
  "The processes running in terminal buffers, as (PID . BUFFER): what the shells
started, and what any of that but Claude started in turn, as `nix shell' does."
  (cl-loop for buffer in (buffer-list)
           for shell = (+claude--terminal-pid buffer)
           when shell
           nconc (cl-loop for pid in (+claude--children shell)
                          collect (cons pid buffer)
                          unless (+claude--argv pid)
                          nconc (mapcar (lambda (child) (cons child buffer))
                                        (+claude--children pid)))))

(defun +claude--flags (args)
  "The flags in Claude's ARGS, minus the ones a restore sets itself."
  (let (flags)
    (while args
      (pcase (pop args)
        ((or "-n" "--name" "--session-id") (pop args))
        ((or "-r" "--resume")           ; optional value: an id or search term
         (unless (string-prefix-p "-" (or (car args) "-")) (pop args)))
        ((or "-c" "--continue" "--fork-session"))
        (arg (push arg flags))))
    (nreverse flags)))

(defun +claude--registration (pid)
  "What the Claude in process PID says about itself in Claude's sessions dir."
  (ignore-errors
    (with-temp-buffer
      (insert-file-contents (expand-file-name (format "sessions/%d.json" pid) +claude-dir))
      (json-parse-buffer :object-type 'plist :null-object nil :false-object nil))))

(defun +claude--open-p (session)
  "Whether some running Claude has SESSION open, by Claude's sessions dir: one
in a terminal Emacs can't see, say."
  (cl-loop for file in (file-expand-wildcards (expand-file-name "sessions/*.json" +claude-dir))
           for pid = (string-to-number (file-name-base file))
           thereis (and (> pid 0)
                        (+claude--argv pid) ; alive, and still Claude
                        (equal (plist-get (+claude--registration pid) :sessionId) session))))

(defun +claude--continued-in (session)
  "The session SESSION's conversation went on in, if its transcript says so.
A busy session whose terminal hangs up goes on in the background under a new
id, and Claude marks the old transcript with that id. A turn after the mark
means the old session was resumed after all, and the mark no longer holds."
  (when-let* (((and session (string-match-p "\\`[0-9a-f-]+\\'" session)))
              (file (car (file-expand-wildcards
                          (expand-file-name (concat "projects/*/" session ".jsonl")
                                            +claude-dir))))
              (size (file-attribute-size (file-attributes file))))
    (with-temp-buffer
      ;; only a few bookkeeping entries follow the mark
      (ignore-errors (insert-file-contents file nil (max 0 (- size 65536)) size))
      (goto-char (point-max))
      (catch 'found
        (while (re-search-backward "^{" nil t)
          (let ((entry (ignore-errors
                         (json-parse-string (buffer-substring (point) (line-end-position))
                                            :object-type 'plist :null-object nil
                                            :false-object nil))))
            (pcase (plist-get entry :type)
              ("continued-in" (throw 'found (plist-get entry :continuedInSessionId)))
              ((or "user" "assistant") (throw 'found nil)))))))))

(defun +claude--now (session)
  "The session SESSION's conversation lives in now, following continued-in."
  (let ((hops 0) next)
    (while (and (< hops 8) (setq next (+claude--continued-in session)))
      (setq session next hops (1+ hops)))
    session))

(defun +claude--job (session sessions)
  "The background session in SESSIONS whose conversation is SESSION."
  (seq-find (lambda (s) (and (equal (plist-get s :kind) "background")
                             (equal (plist-get s :sessionId) session)))
            sessions))

(defun +claude--titled (buffer sessions)
  "The background SESSIONS that the title of BUFFER's terminal names, by id."
  (when-let* ((title (if (eq (buffer-local-value 'major-mode buffer) 'ghostel-mode)
                         (buffer-local-value 'ghostel-title buffer)
                       (buffer-local-value '+claude--title buffer))))
    (cl-loop for session in sessions
             for name = (plist-get session :name)
             when (and name (equal (plist-get session :kind) "background")
                       ;; Claude may put a symbol before the name, as while it works
                       (string-match-p (concat "\\`\\(?:. \\)?" (regexp-quote name) "\\'")
                                       title))
             collect (plist-get session :id))))

(defun +claude--viewers (sessions processes)
  "The background SESSIONS that terminal PROCESSES show, as (ID . BUFFER).
`claude attach ID' shows ID. After ←, there or in a Claude whose own session
went to the background, the terminal shows what was picked in Claude's agent
view, by its title, or that view itself. With the view, a buffer still counts
as showing the session it showed before, while no other buffer does."
  (let (viewers viewing)
    (pcase-dolist (`(,pid . ,buffer) processes)
      (when-let* ((argv (+claude--argv pid))
                  ;; a Claude listed with its pid runs its own session
                  ((not (seq-find (lambda (s) (eql (plist-get s :pid) pid)) sessions))))
        (let* ((arg (and (equal (cadr argv) "attach") (nth 2 argv)))
               (titled (+claude--titled buffer sessions))
               (last (buffer-local-value '+claude--showing buffer))
               (id (cond ((and arg (string-match-p "\\`[0-9a-f]\\{8\\}\\'" arg)) arg)
                         ((and arg (plist-get (+claude--job arg sessions) :id)))
                         ((member last titled) last) ; of several with that name
                         (t (car titled)))))
          (if id
              (push (cons id buffer) viewers)
            (push (cons pid buffer) viewing)))))
    (pcase-dolist (`(,pid . ,buffer) (nreverse viewing))
      (when-let* ((id (or (buffer-local-value '+claude--showing buffer)
                          (when-let* ((self (+claude--registration pid)))
                            (or (plist-get self :parkedJobId)
                                (when-let* ((session (plist-get self :sessionId))
                                            (now (+claude--now session))
                                            ((not (equal now session))))
                                  (plist-get (+claude--job now sessions) :id))))))
                  ((not (assoc id viewers))))
        (push (cons id buffer) viewers)))
    (pcase-dolist (`(,id . ,buffer) viewers)
      (with-current-buffer buffer (setq +claude--showing id)))
    (nreverse viewers)))

(defun +claude--by-buffer (sessions processes viewers)
  "The SESSIONS in terminal buffers, as (BUFFER . SESSION): those that VIEWERS
says are shown, and those running in PROCESSES."
  (cl-loop for (key . buffer) in (append viewers processes) ; an id, or a pid
           for session = (seq-find (lambda (s) (member key (list (plist-get s :id)
                                                                 (plist-get s :pid))))
                                   sessions)
           when session collect (cons buffer session)))

(defun +claude--workspaces-of (buffer)
  "The names of the workspaces BUFFER belongs to."
  (when (bound-and-true-p persp-mode)
    (cl-loop for workspace in (+workspace-list)
             when (persp-contain-buffer-p buffer workspace)
             collect (persp-name workspace))))

(defun +claude--in-terminals (sessions processes)
  "The SESSIONS running in terminal PROCESSES, in the form they are recorded in."
  (cl-loop for session in sessions
           for pid = (plist-get session :pid)
           for buffer = (and pid (equal (plist-get session :kind) "interactive")
                             (alist-get pid processes))
           when buffer
           collect (list :session (plist-get session :sessionId)
                         :name (plist-get session :name)
                         :buffer (buffer-name buffer)
                         :workspaces (+claude--workspaces-of buffer)
                         :dir (plist-get session :cwd)
                         :flags (+claude--flags (cdr (+claude--argv pid))))))

(defun +claude--in-background (sessions viewers)
  "The background SESSIONS running or shown, in the form they are recorded in,
with the buffer that VIEWERS says shows one."
  (cl-loop for session in sessions
           for id = (plist-get session :id)
           for viewer = (cdr (assoc id viewers))
           when (and (equal (plist-get session :kind) "background")
                     (or (plist-get session :pid)
                         ;; Without a process, it counts if Claude takes it for
                         ;; running, or if it's done but shown; not if stopped
                         ;; on purpose, or if its conversation went on in
                         ;; another session, as a hangup's leftover.
                         (and (not (equal (plist-get session :state) "stopped"))
                              (or viewer (not (equal (plist-get session :state) "done")))
                              (not (+claude--continued-in (plist-get session :sessionId))))))
           collect (append (list :session (plist-get session :sessionId)
                                 :name (plist-get session :name)
                                 :dir (plist-get session :cwd)
                                 :background id)
                           (when viewer
                             (list :buffer (buffer-name viewer)
                                   :workspaces (+claude--workspaces-of viewer))))))

(defun +claude--into-workspaces (buffer names)
  "Put BUFFER into the workspaces called NAMES, creating the missing ones, or
into the current one when NAMES is empty. Take it out of the current one unless
that is one of them, since Doom adds a buffer there once it shows up. Return
BUFFER."
  (when (bound-and-true-p persp-mode)
    (let ((names (remove persp-nil-name (or names (list (+workspace-current-name))))))
      (dolist (name names)
        (persp-add-buffer buffer (or (+workspace-get name t) (+workspace-new name)) nil nil))
      (unless (member (+workspace-current-name) names)
        ;; Doom kills a buffer removed from its last workspace; this isn't one.
        (let ((persp-autokill-buffer-on-remove nil))
          (persp-remove-buffer buffer (+workspace-current))))))
  buffer)

(defun +claude--buffer-name (old name)
  "What to call the terminal buffer with the session NAME, so far called OLD:
*term*cc*NAME, or *term*cc*TEXT if OLD is *vterm*TEXT, say, or *vterm*cc*TEXT,
as these buffers were called before ghostel. Any other OLD stays."
  (cond ((null old) (concat "*term*cc*" name))
        ((string-match (concat "\\`\\*\\(?:term\\|vterm\\|ghostel\\)\\*\\(?:cc\\*\\)?"
                               "\\(.*?\\)\\(?:<[0-9]+>\\)?\\'")
                       old)
         (let ((text (match-string 1 old)))
           (concat "*term*cc*" (if (equal text "") name text))))
        (t old)))

(defun +claude--name-buffers (by-buffer)
  "Name the buffers of BY-BUFFER, as (BUFFER . SESSION), after Claude."
  (pcase-dolist (`(,buffer . ,session) by-buffer)
    (let* ((old (buffer-name buffer))
           (new (+claude--buffer-name old (plist-get session :name))))
      (unless (or (string-prefix-p "*term*cc*" old) (equal new old))
        (with-current-buffer buffer (rename-buffer new t))))))

(defun +claude--read-record ()
  ;; earlier versions also recorded buffers with the agent view, as :agents
  (seq-remove (lambda (entry) (plist-get entry :agents))
              (ignore-errors
                (with-temp-buffer
                  (insert-file-contents +claude-sessions-file)
                  (read (current-buffer))))))

(defun +claude--write-record (record)
  (make-directory (file-name-directory +claude-sessions-file) t) ; new hosts lack it
  (with-temp-file +claude-sessions-file
    (let ((print-length nil) (print-level nil))
      (prin1 record (current-buffer)))))

(defun +claude--same-p (entry now running)
  "Whether the recorded ENTRY, whose conversation lives in session NOW, is the
RUNNING one's: the same session or background session, or an older session the
conversation went on from."
  (or (member (plist-get running :session) (list now (plist-get entry :session)))
      (and (plist-get entry :background)
           (equal (plist-get entry :background) (plist-get running :background)))))

(defun +claude--shown-p (entry)
  "Whether ENTRY's session was seen in a terminal buffer in this Emacs."
  (or (member (plist-get entry :session) +claude--shown)
      (and (plist-get entry :background)
           (member (plist-get entry :background) +claude--shown))))

(defun +claude--with-buffer (running old)
  "The RUNNING session, given the buffer of its OLD record when it has none and
had none in this Emacs: one that an Emacs restart closed, to be reopened. OLD
holds the record as (NOW . ENTRY), NOW being the session ENTRY lives in now."
  (if-let* (((not (plist-get running :buffer)))
            ((not (+claude--shown-p running)))
            (from (cl-loop for (now . entry) in old
                           thereis (and (plist-get entry :buffer)
                                        (not (+claude--shown-p entry))
                                        (+claude--same-p entry now running)
                                        entry))))
      (append running (list :buffer (plist-get from :buffer)
                            :workspaces (plist-get from :workspaces)))
    running))

(defun +claude--record (running)
  "Fold the RUNNING sessions into the record. A session seen running earlier
leaves it once it has been missing at two checks in a row, so one dying with
Emacs at shutdown can't cost the others their place. An older form of a running
session leaves it at once, its buffer passing on to the running one if that has
none yet."
  (let ((old (mapcar (lambda (entry) (cons (+claude--now (plist-get entry :session)) entry))
                     (+claude--read-record)))
        kept missing)
    (setq +claude--shown (seq-union (cl-loop for r in running
                                             when (plist-get r :buffer)
                                             nconc (delq nil (list (plist-get r :session)
                                                                   (plist-get r :background))))
                                    +claude--shown)
          running (mapcar (lambda (r) (+claude--with-buffer r old)) running))
    (pcase-dolist (`(,now . ,entry) old)
      (let ((id (plist-get entry :session)))
        (cond ((seq-some (lambda (r) (+claude--same-p entry now r)) running)) ; recorded afresh
              ((not (member id +claude--seen)) (push entry kept)) ; not reopened yet
              ((member id +claude--missing))  ; missing twice: ended
              (t (push id missing) (push entry kept)))))
    (setq +claude--seen (seq-union (mapcar (lambda (r) (plist-get r :session)) running)
                                   +claude--seen)
          +claude--missing missing)
    (+claude--write-record (append running (nreverse kept)))))

(defun +claude--check ()
  (when (executable-find +claude-program)
    (+claude--agents-async
     (lambda (sessions)
       (let* ((processes (+claude--terminal-processes))
              (viewers (+claude--viewers sessions processes)))
         (+claude--name-buffers (+claude--by-buffer sessions processes viewers))
         (+claude--record (append (+claude--in-terminals sessions processes)
                                  (+claude--in-background sessions viewers))))))))

(defun +claude--shell-command (args shell)
  "The command line running Claude with ARGS, quoted for SHELL."
  (mapconcat (lambda (arg)
               (cond ((string-match-p "\\`[[:alnum:]_./:=@%+,-]+\\'" arg) arg)
                     ((string-suffix-p "fish" shell)
                      (concat "'" (replace-regexp-in-string "[\\']" "\\\\\\&" arg) "'"))
                     (t (shell-quote-argument arg))))
             (cons +claude-program args) " "))

(defun +claude--launch (dir name &rest commands)
  "Type Claude COMMANDS, each a list of arguments, into the shell of a new
terminal buffer NAME started in DIR, to run one after another."
  (require +claude-terminal)            ; a fresh Emacs hasn't loaded it yet
  (let* ((default-directory (file-name-as-directory
                             (expand-file-name (if (and dir (file-directory-p dir)) dir "~"))))
         (name (generate-new-buffer-name name))
         (line (lambda (shell)
                 (mapconcat (lambda (args) (+claude--shell-command args shell)) commands "; "))))
    (pcase +claude-terminal
      ('ghostel
       (with-current-buffer (ghostel-create name)
         (ghostel-send-string (concat (funcall line (car (ensure-list ghostel-shell))) "\r"))
         (current-buffer)))
      ('vterm
       (with-current-buffer (save-window-excursion (vterm name))
         (vterm-send-string (funcall line vterm-shell))
         (vterm-send-return)
         (current-buffer))))))

(defun +claude--start-background (dir args)
  "Start Claude with ARGS in the background, in DIR, and return the session's id.
`--bg --resume' copies a session that turns out to be running already; such a
copy, brand new, is deleted again, and nothing is returned."
  (let ((default-directory (file-name-as-directory (expand-file-name dir))))
    (with-temp-buffer
      (apply #'call-process +claude-program nil t nil "--bg" args)
      (let* ((output (string-trim (ansi-color-filter-apply (buffer-string))))
             (id (and (string-match "backgrounded\\W+\\([0-9a-f]\\{8\\}\\)" output)
                      (match-string 1 output))))
        (cond
         ((null id) (user-error "Claude: %s" output))
         ((string-match "started a copy \\(?:of that conversation \\)?as \\([0-9a-f]\\{8\\}\\)"
                        output)
          (when (equal (match-string 1 output) id)
            (call-process +claude-program nil nil nil "rm" id))
          (user-error "Claude: %s" output))
         (t id))))))

(defun +claude--background-args (dir args)
  "Start Claude with ARGS in the background, in DIR, and return the arguments
that show the session in a terminal. Those are ARGS themselves where only a
terminal will do, for Claude to ask whether to trust DIR, as it does every time
in the home directory; ← then moves the session to the background."
  (condition-case err
      (list "attach" (+claude--start-background dir args))
    (user-error (if (string-match-p "not trusted" (error-message-string err))
                    args
                  (signal (car err) (cdr err))))))

(defun +claude--label (entry)
  (format "%s  %s  [%s]" (plist-get entry :name)
          (abbreviate-file-name (plist-get entry :dir))
          (if (plist-get entry :buffer)
              (string-join (plist-get entry :workspaces) ", ")
            "background")))

(defun +claude--plan (entry sessions shown)
  "What reopening the recorded ENTRY takes, given the listed SESSIONS and the
ids of those SHOWN in terminal buffers: nil, (attach ID), (respawn ID) or (resume
SESSION)."
  (let* ((recorded (plist-get entry :session))
         (now (+claude--now recorded))
         (job (or (+claude--job now sessions)
                  (and (equal now recorded)
                       (plist-get entry :background)
                       (seq-find (lambda (s)
                                   (and (equal (plist-get s :kind) "background")
                                        (equal (plist-get s :id) (plist-get entry :background))))
                                 sessions))))
         (id (plist-get job :id)))
    (cond
     ((or (member now shown) (and id (member id shown))) nil)
     ((null job)
      (cond ((or (seq-find (lambda (s) (and (plist-get s :pid)
                                            (equal (plist-get s :sessionId) now)))
                           sessions)
                 (+claude--open-p now))
             nil)                       ; running in a terminal outside Emacs
            ((plist-get entry :buffer) (list 'resume now))))
     ((equal (plist-get job :state) "stopped") nil) ; stopped on purpose
     ;; Reopen its buffer as a view of it, which wakes it if it isn't running,
     ;; or else just restart it, in place either way: `--bg --resume' starts a
     ;; copy of a session the daemon believes running.
     ((plist-get entry :buffer) (list 'attach id))
     ((not (plist-get job :pid)) (list 'respawn id)))))

(defun +claude--reopening-p (reopened)
  (let ((where (cdr reopened)))
    (if (bufferp where)
        (buffer-live-p where)
      (< (float-time (time-since where)) 120))))

(defun +claude/restore-sessions (&optional pick)
  "Reopen the recorded Claude sessions that aren't running or aren't shown.
A session's buffer reopens as `claude attach', which wakes the session if
it isn't running. One that Claude ran in the terminal itself, and that died
with Emacs, goes on in the background first, under the same id, or in the
terminal again where Claude has to ask for trust; one in the background without
a buffer is just respawned. Claude's continued-in marks lead to where a
conversation went on, so its latest form reopens, and no conversation starts
twice. Buffers get their names back, as `+claude--buffer-name' has them, and go
back into their workspaces. With a prefix argument, pick which to reopen; the
rest are forgotten."
  (interactive "P")
  (let*
      ((sessions (+claude--agents))
       (processes (+claude--terminal-processes))
       (record (+claude--read-record))
       (shown (append (mapcar #'car (+claude--viewers sessions processes))
                      (mapcar (lambda (s) (plist-get s :session))
                              (+claude--in-terminals sessions processes))
                      (mapcar #'car (setq +claude--reopened
                                          (seq-filter #'+claude--reopening-p
                                                      +claude--reopened)))))
       ;; of two entries for one conversation, one with a buffer wins
       (todo (cl-loop with targets = nil
                      for entry in (seq-sort-by (lambda (e) (if (plist-get e :buffer) 0 1))
                                                #'< record)
                      for plan = (+claude--plan entry sessions shown)
                      when (and plan (not (member (cadr plan) targets)))
                      do (push (cadr plan) targets)
                      and collect (cons entry plan)))
       (failed nil))
    (when pick
      (let ((chosen (completing-read-multiple
                     "Reopen: " (mapcar (lambda (x) (+claude--label (car x))) todo) nil t)))
        (+claude--write-record
         (seq-remove (lambda (s) (and (assq s todo)
                                      (not (member (+claude--label s) chosen))))
                     record))
        (setq todo (seq-filter (lambda (x) (member (+claude--label (car x)) chosen)) todo))))
    (pcase-dolist (`(,entry . ,plan) todo)
      (let* ((name (plist-get entry :name))
             (buffer (+claude--buffer-name (plist-get entry :buffer) name))
             (dir (plist-get entry :dir))
             (flags (plist-get entry :flags))
             (show (lambda (args)
                     (+claude--into-workspaces (+claude--launch dir buffer args)
                                               (plist-get entry :workspaces)))))
        (condition-case err
            (push (cons (cadr plan)
                        (pcase plan
                          (`(respawn ,id) ; returns at once
                           (call-process +claude-program nil 0 nil "respawn" id)
                           (current-time))
                          (`(attach ,id) (funcall show (list "attach" id)))
                          (`(resume ,session)
                           (funcall show
                                    (+claude--background-args
                                     dir
                                     (append
                                      flags
                                      ;; all of them within reach of claude.ai and the phone
                                      (unless (member "--remote-control" flags)
                                        '("--remote-control"))
                                      (list "--resume" session)
                                      (when name (list "--name" name))))))))
                  +claude--reopened)
          (user-error (push (format "%s: %s" (or name "?") (error-message-string err))
                            failed)))))
    (let ((n (- (length todo) (length failed))))
      (message "Reopened %d Claude session%s%s" n (if (= n 1) "" "s")
               (if failed (concat "; not: " (string-join (nreverse failed) "; ")) "")))))

(defun +claude--home (buffer session)
  "The workspace to show BUFFER in, with its SESSION. Showing a buffer in another
workspace adds it there as well, so it can belong to several: the one named in
the buffer's name, the session's or their directories comes first, then the
current one, then any but the main one."
  (when-let* ((workspaces (+claude--workspaces-of buffer)))
    (let ((about (string-join (list (buffer-name buffer)
                                    (or (plist-get session :name) "")
                                    (or (plist-get session :cwd) "")
                                    (buffer-local-value 'default-directory buffer))
                              "\n"))
          (others (remove +workspaces-main workspaces))
          (case-fold-search t))
      (or (with-syntax-table (standard-syntax-table)
            (seq-find (lambda (name)
                        (string-match-p (concat "\\b" (regexp-quote name) "\\b") about))
                      others))
          (car (member (+workspace-current-name) workspaces))
          (car others)
          (car workspaces)))))

(defun +claude--state (session)
  (let ((state (plist-get session :state)))
    (cond ((null session) "session list")
          ((equal state "blocked") "needs input")
          ((or (equal state "working") (equal (plist-get session :status) "busy")) "working")
          (t (or state "idle")))))

(defun +claude--choose (prompt names annotate &optional new)
  "Ask with PROMPT for one of NAMES, listed in this order, the first being the
default, each with what ANNOTATE says about it. With NEW, take other names too."
  (let* ((width (apply #'max (mapcar #'string-width names)))
         (annotate (lambda (name)
                     (concat (make-string (- (+ width 2) (string-width name)) ?\s)
                             (funcall annotate name)))))
    (completing-read prompt
                     (lambda (string predicate action)
                       (if (eq action 'metadata)
                           `(metadata (annotation-function . ,annotate)
                                      (display-sort-function . identity)
                                      (cycle-sort-function . identity))
                         (complete-with-action action names string predicate)))
                     nil (not new) nil nil (car names))))

(defun +claude--show (buffer workspace)
  "Show BUFFER in WORKSPACE, or in the current one if that is nil."
  (when (and workspace (not (equal workspace (+workspace-current-name))))
    (+workspace/switch-to workspace))
  (if-let* ((window (get-buffer-window buffer)))
      (select-window window)
    (switch-to-buffer buffer)))

(defun +claude/switch-to-session ()
  "Pick one of the terminal buffers with Claude in them, and show it in its
workspace. The one used last comes first, and the one shown here last."
  (interactive)
  (let* ((sessions (+claude--agents))
         (processes (+claude--terminal-processes))
         (by-buffer (+claude--by-buffer sessions processes
                                        (+claude--viewers sessions processes)))
         (claudes (cl-loop for (pid . buffer) in processes
                           when (+claude--argv pid) collect buffer))
         (buffers (seq-filter (lambda (b) (memq b claudes)) (buffer-list (selected-frame))))
         (here (window-buffer))
         (names (mapcar #'buffer-name (if (memq here buffers)
                                          (append (remq here buffers) (list here))
                                        buffers))))
    (unless names (user-error "No terminal buffer has Claude in it"))
    (let* ((about (lambda (name)
                    (let* ((buffer (get-buffer name))
                           (session (alist-get buffer by-buffer)))
                      (format "%-12s  %-12s  %s"
                              (+claude--state session)
                              (or (+claude--home buffer session) "")
                              (or (plist-get session :name) "")))))
           (buffer (get-buffer (+claude--choose "Claude session: " names about)))
           (home (+claude--home buffer (alist-get buffer by-buffer))))
      (+claude--show buffer home))))

(defun +claude--last-used (session)
  "When SESSION's transcript last changed, in seconds, or 0 if it has none."
  (if-let* ((file (car (file-expand-wildcards
                        (expand-file-name (format "projects/*/%s.jsonl" (plist-get session :sessionId))
                                          +claude-dir)))))
      (float-time (file-attribute-modification-time (file-attributes file)))
    0))

(defun +claude--unopened (sessions viewers)
  "The background SESSIONS that VIEWERS says no buffer shows, the last used first,
without those whose conversation went on in another session."
  (seq-sort-by #'+claude--last-used #'>
               (seq-filter (lambda (s)
                             (and (equal (plist-get s :kind) "background")
                                  (not (assoc (plist-get s :id) viewers))
                                  (not (+claude--continued-in (plist-get s :sessionId)))))
                           sessions)))

(defun +claude--read-unopened ()
  "Ask for a session that no buffer shows."
  (let* ((sessions (+claude--agents))
         (unopened (+claude--unopened
                    sessions (+claude--viewers sessions (+claude--terminal-processes))))
         (titles (mapcar (lambda (s) (plist-get s :name)) unopened))
         (choices (cl-loop for s in unopened
                           for (name id) = (list (plist-get s :name) (plist-get s :id))
                           collect (cons (cond ((null name) id)
                                               ((> (seq-count (lambda (n) (equal n name)) titles) 1)
                                                (format "%s (%s)" name id))
                                               (t name))
                                         s))))
    (unless choices (user-error "Every Claude session has a buffer already"))
    (cdr (assoc (+claude--choose
                 "Revive Claude session: " (mapcar #'car choices)
                 (lambda (name)
                   (let* ((s (cdr (assoc name choices)))
                          (used (+claude--last-used s)))
                     (format "%-12s  %-10s  %s"
                             (cond ((plist-get s :pid) (+claude--state s))
                                   ((equal (plist-get s :state) "stopped") "stopped")
                                   (t "asleep"))
                             (if (zerop used) "unused" (format-time-string "%F" used))
                             (abbreviate-file-name (or (plist-get s :cwd) ""))))))
                choices))))

(defun +claude--suggest-workspace (name)
  "The workspace called like the session NAME, going by letters and digits only,
as job-search for JobSearch2026, or else the current one."
  (let* ((plain (lambda (s) (downcase (replace-regexp-in-string "[^[:alnum:]]" "" s))))
         (session (funcall plain (or name "")))
         (alike (seq-filter (lambda (workspace)
                              (let ((w (funcall plain workspace)))
                                (and (not (equal workspace +workspaces-main))
                                     (not (equal w ""))
                                     (string-search w session))))
                            (+workspace-list-names))))
    (or (car (seq-sort-by #'length #'> alike))
        (+workspace-current-name))))

(defun +claude--read-workspace (suggested)
  "Ask for a workspace, SUGGESTED first. A new name is fine too."
  (let ((current (+workspace-current-name)))
    (+claude--choose "Workspace: "
                     (cons suggested (remove suggested (+workspace-list-names)))
                     (lambda (name) (if (equal name current) "current" ""))
                     t)))

(defun +claude--suggest-name (workspace other)
  "A buffer name for a session in WORKSPACE: after the workspace, or after OTHER
if that is the main one or has a buffer with Claude already."
  (concat "*term*cc*"
          (if (or (equal workspace +workspaces-main)
                  (seq-some (lambda (buffer)
                              (and (string-prefix-p "*term*cc*" (buffer-name buffer))
                                   (equal (+claude--home buffer nil) workspace)))
                            (buffer-list)))
              other
            workspace)))

(defun +claude--session-name (bufname)
  "The name for the session in a buffer called BUFNAME."
  (if (string-prefix-p "*term*cc*" bufname)
      (string-remove-prefix "*term*cc*" bufname)
    (string-trim bufname "\\*+" "\\*+")))

(defun +claude--folder (workspace)
  "The folder in use in WORKSPACE: where its file or Claude buffer used last is."
  (let* ((buffer (unless (equal workspace (+workspace-current-name))
                   (seq-find (lambda (b)
                               (and (or (buffer-file-name b)
                                        (string-prefix-p "*term*cc*" (buffer-name b)))
                                    (member workspace (+claude--workspaces-of b))))
                             (buffer-list))))
         (dir (if buffer (buffer-local-value 'default-directory buffer) default-directory)))
    (or (doom-project-root dir) dir)))

(defun +claude--open (dir workspace bufname args)
  "Show what Claude with ARGS shows, in a new terminal buffer BUFNAME started in
DIR, in WORKSPACE, which is created if need be."
  (+claude--show (+claude--into-workspaces (+claude--launch dir bufname args)
                                           (list workspace))
                 workspace)
  (run-with-timer 15 nil #'+claude--check))

(defun +claude/new-session (workspace dir bufname)
  "Start a Claude session in DIR, in the background, and show it in WORKSPACE, in
a terminal buffer called BUFNAME. The session is called what follows *term*cc*
there."
  (interactive
   (let* ((workspace (+claude--read-workspace (+workspace-current-name)))
          (dir (read-directory-name "Directory: " (+claude--folder workspace))))
     (list workspace dir
           (read-string "Buffer name: "
                        (+claude--suggest-name
                         workspace (file-name-nondirectory (directory-file-name dir)))))))
  (+claude--open dir workspace bufname
                 (+claude--background-args
                  dir (append +claude-new-session-args
                              (list "--name" (+claude--session-name bufname))))))

(defun +claude/revive-session (session workspace bufname)
  "Show SESSION, which no terminal buffer shows yet, in WORKSPACE, in a new one
called BUFNAME. That wakes it if it's asleep, and has it recorded for
`+claude/restore-sessions'."
  (interactive
   (let* ((session (+claude--read-unopened))
          (name (plist-get session :name))
          (workspace (+claude--read-workspace (+claude--suggest-workspace name))))
     (list session workspace
           (read-string "Buffer name: "
                        (+claude--suggest-name workspace (or name (plist-get session :id)))))))
  (+claude--open (plist-get session :cwd) workspace bufname
                 (list "attach" (plist-get session :id))))

;; Esc leaves insert state in ghostel, as in vterm; by default it would go to a
;; full-screen program such as Claude, which it interrupts. C-c C-r sends it there.
(setq evil-ghostel-escape 'evil)

(unless +claude--timer
  (setq +claude--timer (run-with-timer 60 60 #'+claude--check)))

(map! :leader
      (:prefix-map ("j" . "claude jobs")
       :desc "Switch to session"   "j" #'+claude/switch-to-session
       :desc "New session"         "n" #'+claude/new-session
       :desc "Revive a session"    "r" #'+claude/revive-session
       :desc "Reopen all sessions" "a" #'+claude/restore-sessions))
