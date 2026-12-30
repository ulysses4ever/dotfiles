# hledger-deploy [--with-pending]: put the latest commit of the hledger-web
# fork (~/Dev/hledger, branch web-mobile) into service. It builds that commit,
# runs its own tests, pins it in the dotfiles' flake.lock with a commit of its
# own, and switches the system to that commit; uncommitted work in either
# checkout is not deployed. It refuses when the running system is not what the
# dotfiles' last commit builds, since the switch would then change more than
# hledger-web: commits not switched to yet would go live, and a system that
# was switched from uncommitted files would lose those changes.
# --with-pending goes on all the same.
#
# To go back: `sudo nixos-rebuild switch --rollback`, then revert the lock
# commit in the dotfiles, so that the next switch does not bring the build back.
set -euo pipefail

dotfiles=${HLEDGER_DEPLOY_DOTFILES:-/home/artem/dotfiles}
fork=${HLEDGER_DEPLOY_FORK:-/home/artem/Dev/hledger}
branch=${HLEDGER_DEPLOY_BRANCH:-web-mobile}
host=${HLEDGER_DEPLOY_HOST:-um690}
services=(hledger-web-family hledger-showroom)

say() { echo "hledger-deploy: $*"; }
die() { say "$*" >&2; exit 1; }
pinned() { jq -r '.nodes."hledger-src".locked.rev' "$dotfiles/flake.lock"; }
# The lock without the pin, to see that nothing else in it changed.
rest_of_lock() { jq -S 'del(.nodes."hledger-src".locked)'; }

pending=
case "$*" in
  "") ;;
  --with-pending) pending=yes ;;
  *) die "the only argument is --with-pending, not: $*" ;;
esac

[ -z "$(git -C "$dotfiles" status --porcelain -- flake.lock)" ] ||
  die "flake.lock in $dotfiles has uncommitted changes; commit or undo them first"
head=$(git -C "$dotfiles" rev-parse HEAD)
restore_lock() { git -C "$dotfiles" show "$head:flake.lock" >"$dotfiles/flake.lock"; }

rev=$(git -C "$fork" rev-parse --verify --quiet "refs/heads/$branch") || die "no branch $branch in $fork"
subject=$(git -C "$fork" log -1 --format=%s "$rev")
old=$(pinned) || die "cannot read the pin in $dotfiles/flake.lock"
[ -z "$(git -C "$fork" status --porcelain)" ] ||
  say "note: $fork has uncommitted changes, which are not part of the deploy"
if [ "$old" = "$rev" ]; then
  say "flake.lock is already at ${rev:0:9} ($subject); if that is not running yet, the system needs a switch"
  exit 0
fi

flake="git+file://$dotfiles?rev=$head#nixosConfigurations.$host.config.system.build"
if [ -z "$pending" ]; then
  say "checking that the running system is the dotfiles' last commit"
  committed=$(nix eval --raw "$flake.toplevel.outPath") || die "the dotfiles' last commit does not evaluate"
  [ "$(readlink -f /run/current-system)" = "$committed" ] ||
    die "the running system is not what the dotfiles' last commit builds: either commits wait for a switch, or it was switched from uncommitted files. A deploy switches to the last commit plus the new pin, which would put the first into service and take the second out. Commit or switch first, or pass --with-pending to go on anyway"
fi

say "building ${rev:0:9} ($subject)"
out=$(nix build --no-link --print-out-paths "$flake.hledger-web" \
  --override-input hledger-src "git+file://$fork?ref=$branch&rev=$rev") || die "the build failed; nothing was changed"

say "testing $out"
log=$(mktemp)
trap 'rm -f "$log"' EXIT
if ! "$out/bin/hledger-web" --test >"$log" 2>&1; then
  tail -n 40 "$log"
  die "the tests failed; nothing was changed"
fi

[ "$(git -C "$dotfiles" rev-parse HEAD)" = "$head" ] ||
  die "$dotfiles got another commit meanwhile; nothing was changed, run this again"
if ! nix flake update hledger-src --flake "$dotfiles" ||
  [ "$(pinned)" != "$rev" ] ||
  [ "$(rest_of_lock <"$dotfiles/flake.lock")" != "$(git -C "$dotfiles" show "$head:flake.lock" | rest_of_lock)" ]; then
  restore_lock
  die "updating flake.lock did not give ${rev:0:9} and that alone; the lock is as it was, nothing was deployed"
fi
if ! git -C "$dotfiles" commit --quiet -m "um690: hledger-web at ${rev:0:9} ($subject)" -- flake.lock; then
  restore_lock
  die "could not commit flake.lock; the lock is as it was, nothing was deployed"
fi

# From the commit, not the checkout, whose other changes are not ours to activate.
new=$(git -C "$dotfiles" rev-parse HEAD)
say "switching the system to ${new:0:9}"
if ! sudo nixos-rebuild switch --flake "git+file://$dotfiles?rev=$new#$host"; then
  restore_lock
  git -C "$dotfiles" commit --quiet -m "um690: hledger-web back at ${old:0:9}, the switch failed" -- flake.lock ||
    die "the switch failed; flake.lock is back at ${old:0:9} but not committed"
  # A switch can fail after it has activated the new system.
  die "the switch failed and flake.lock is back at ${old:0:9}; if the new system is running all the same, sudo nixos-rebuild switch --rollback takes it back"
fi

sleep 1
state=$(systemctl is-active "${services[@]}") || down=yes
say "${services[*]}: ${state//$'\n'/ }"
running=$(systemctl show --property=ExecStart --value "${services[0]}") || true
running=${running#*path=}
say "running ${running%% *}"
[ -z "${down:-}" ] || die "a service is not running; to go back: sudo nixos-rebuild switch --rollback, then revert ${new:0:9} in $dotfiles"
