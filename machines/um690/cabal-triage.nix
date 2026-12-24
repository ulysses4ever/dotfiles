# cabal-triage.nix — the daily triage of haskell/cabal's new pull requests.
# Artem, 2026-12-08: "triage document should be put in a private repo
# ulysses4ever/cabal-notes", then on 2026-12-19: "it should be daily and the
# report should come as an issue".
#
# `claude -p` follows METHOD.md in ~/Dev/cabal-notes and writes one file,
# triage/YYYY-MM-DD.md, covering the pull requests created since the previous
# file; this script, not Claude, commits that file and pushes it, unsigned, as
# gpg cannot be unlocked from a unit, then posts it as an issue of cabal-notes.
#
# The run reads pull requests that anyone can write, so it is fenced in:
# - its gh uses a read-only token, ~/.config/cabal-triage/gh-token (a
#   fine-grained token with read access to public repositories and nothing
#   else), so nothing in a pull request can make it comment, label or push on
#   GitHub; without the token the unit fails rather than run with artem's own
#   login;
# - --restricted: no user or project settings, file tools only in the working
#   directories, shell commands only those allowed below, and writes only
#   under triage/;
# - the commit takes exactly the new file, and fails on any other change.
#
# Master's code, for checking what a pull request claims, is a clone of its
# own, ~/.cache/cabal-triage/cabal. `journalctl -u cabal-triage` has the run's
# closing summary. Persistent: a Tuesday night with the machine off runs at
# the next boot.
{ config, lib, pkgs, pkgsUnstable, ... }:

let
  home = "/home/artem";
  notes = "${home}/Dev/cabal-notes";
  cabal = "${home}/.cache/cabal-triage/cabal";
  tokenFile = "${home}/.config/cabal-triage/gh-token";
  notesUrl = "https://github.com/ulysses4ever/cabal-notes.git";

  # What the run may do in the shell: read GitHub through gh, read and fetch
  # the clone of haskell/cabal, and read text. No interpreters, no sed or awk:
  # files are written with the file tools, which may only touch triage/.
  allowedTools = [
    "Read"
    "Glob"
    "Grep"
    "Edit(/${notes}/triage/**)"
    "Agent"
    "Bash(gh pr list:*)"
    "Bash(gh pr view:*)"
    "Bash(gh pr diff:*)"
    "Bash(gh pr checks:*)"
    "Bash(gh issue view:*)"
    "Bash(gh run view:*)"
    "Bash(gh api:*)"
    "Bash(git -C ${cabal}:*)"
    "Bash(jq:*)"
    "Bash(cat:*)"
    "Bash(head:*)"
    "Bash(tail:*)"
    "Bash(wc:*)"
    "Bash(sort:*)"
    "Bash(uniq:*)"
    "Bash(cut:*)"
    "Bash(grep:*)"
    "Bash(ls:*)"
    "Bash(date:*)"
  ];

  script = pkgs.writeShellScript "cabal-triage" ''
    set -euo pipefail

    if [ ! -r ${tokenFile} ]; then
      echo "cabal-triage: no read-only token at ${tokenFile}, so not running; see cabal-triage.nix in ~/dotfiles" >&2
      exit 1
    fi

    today=$(date -u +%F)
    out="triage/$today.md"

    cd ${notes}
    git pull --quiet --ff-only ${notesUrl} main
    if [ -e "$out" ]; then
      echo "cabal-triage: $out exists already"
      exit 0
    fi
    previous=$(ls triage/*.md 2>/dev/null | sort | tail -n 1)
    if [ -n "$previous" ]; then
      since=$(basename "$previous" .md)
    else
      since=$(date -u -d '1 day ago' +%F)
    fi

    mkdir -p "$(dirname ${cabal})"
    if [ -d ${cabal}/.git ]; then
      git -C ${cabal} fetch --quiet origin
      git -C ${cabal} checkout --quiet --detach origin/master
    else
      git clone --quiet --filter=blob:none https://github.com/haskell/cabal ${cabal}
    fi

    prompt="Triage the open pull requests of haskell/cabal created on or after $since (the date of the previous triage file, $previous), for the maintainer ulysses4ever. Follow METHOD.md in the current directory exactly, with these specifics for this run. Write the result to $out (today is $today, UTC). A clone of haskell/cabal with master checked out is at ${cabal}, for reading code: run git there as \`git -C ${cabal} ...\`; you may fetch refs/pull/N/head into it. You can write files only under triage/, and the shell runs only gh, git in that clone, jq and commands that read text. Do not commit or push: the script that started you commits $out. End with the category counts."

    GH_TOKEN=$(cat ${tokenFile}) GH_PROMPT_DISABLED=1 claude -p "$prompt" \
      --model opus \
      --restricted --strict-mcp-config \
      --tools "Bash,Read,Write,Edit,Glob,Grep,Agent" \
      --permission-mode dontAsk \
      --add-dir ${cabal} \
      --allowedTools ${lib.escapeShellArgs allowedTools}

    changes=$(git status --porcelain)
    if [ "$changes" != "?? $out" ]; then
      echo "cabal-triage: expected only a new $out, found:" >&2
      echo "$changes" >&2
      exit 1
    fi
    git add "$out"
    git -c commit.gpgsign=false commit --quiet -m "Triage of pull requests opened $since to $today"
    git push --quiet ${notesUrl} HEAD:main
    gh issue create --repo ulysses4ever/cabal-notes --title "PR triage $today" --body-file "$out"
    echo "cabal-triage: pushed $out and posted it as an issue"
  '';
in
{
  systemd.services.cabal-triage = {
    description = "Triage the new pull requests of haskell/cabal into ~/Dev/cabal-notes";
    wants = [ "network-online.target" ];
    after = [ "network-online.target" ];
    # git's credential helper for github.com is gh, which pulls and pushes
    # cabal-notes over HTTPS with artem's login, as a unit has no ssh agent.
    path = [ pkgs.gh pkgs.git pkgs.coreutils pkgs.jq pkgs.gnugrep pkgsUnstable.claude-code ];
    serviceConfig = {
      Type = "oneshot";
      User = "artem";
      Environment = [ "HOME=${home}" "XDG_RUNTIME_DIR=/run/user/1000" ];
      ExecStart = script;
      TimeoutStartSec = "3h";
      NoNewPrivileges = true;
      PrivateTmp = true;
    };
  };

  # Every night, in the machine's time zone.
  systemd.timers.cabal-triage = {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnCalendar = "*-*-* 22:00:00"; Persistent = true; };
  };
}
