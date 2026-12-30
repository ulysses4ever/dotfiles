# receipt-reader.nix — reads receipt photos for the family's hledger-web
# (finance.nix), whose add form has a camera button (2026-12-30). The design:
# ~/Dev/accounting/receipt-prefill-design.md.
#
# hledger-web has no network and no sight of Claude's login, and keeps it that
# way: its --receipt-reader is receipt-reader-client.py, which passes the
# request on to the socket here. Each connection starts receipt-reader.py,
# which runs `claude -p` with artem's login on that one photo and prints the
# answer. No key and no separate account.
#
# Anything can be printed on a receipt, so the run is fenced in: Claude is
# handed the photo in the message and has no tools at all, and hledger-web
# checks each field of the answer. The photo is only ever in memory, never in
# a file.
#
# The socket is for the group finance-web, like hledger-web's own.
# `journalctl -u 'receipt-reader@*'` says why a reading failed.
{ pkgs, pkgsUnstable, ... }:

{
  systemd.sockets.receipt-reader = {
    description = "Receipt photos to read, from the family's hledger-web";
    wantedBy = [ "sockets.target" ];
    socketConfig = {
      ListenStream = "/run/receipt-reader/reader.sock";
      Accept = true;
      SocketUser = "artem";
      SocketGroup = "finance-web";
      SocketMode = "0660";
      # A third at a time is hung up on, which the client reports as a failure.
      MaxConnections = 2;
    };
  };

  systemd.services."receipt-reader@" = {
    description = "Read a receipt photo with Claude";
    path = [ pkgsUnstable.claude-code ];
    # A failed reading is told to the person at the form; it should not stay
    # in `systemctl --failed` as well.
    unitConfig.CollectMode = "inactive-or-failed";
    serviceConfig = {
      User = "artem";
      Environment = [ "HOME=/home/artem" "RECEIPT_MODEL=sonnet" ];
      ExecStart = "${pkgs.python3}/bin/python3 ${./receipt-reader.py}";
      StandardInput = "socket";
      StandardOutput = "socket";
      StandardError = "journal";
      # The script stops Claude after 25 s; this is for a caller that never
      # finishes its request, which would keep one of the two places.
      RuntimeMaxSec = 35;
      TimeoutStopSec = 5;
      NoNewPrivileges = true;
      # Nothing of a reading on the disk: "disconnected" is a tmpfs of its own
      # for what Claude Code may put in /tmp, where `true` would be a directory
      # on the disk; and no swap, as the photo is in the processes' memory.
      PrivateTmp = "disconnected";
      MemorySwapMax = 0;
    };
  };
}
