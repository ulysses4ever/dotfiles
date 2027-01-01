# receipt-reader.nix — reads receipt photos for the family's hledger-web
# (finance.nix), whose add form has a camera button (2026-12-30). The design:
# ~/Dev/accounting/receipt-prefill-design.md.
#
# hledger-web has no network and no sight of Claude's login, and keeps it that
# way: its --receipt-reader is receipt-reader-client.py, which passes the
# request on to the socket here. Each connection starts receipt-reader.py,
# which runs two readers on that one photo at once: `claude -p` with artem's
# login (no key and no separate account), and receipt-rules.py, a local
# program of text recognition (Tesseract) and rules. If the rules settle every
# field they need, their answer goes out at once; otherwise Claude's does.
#
# Anything can be printed on a receipt, so the run is fenced in: Claude is
# handed the photo in the message and has no tools at all, and hledger-web
# checks each field of the answer, whichever reader gave it. The photo is only
# ever in memory, never in a file: both readers get it on their standard input.
# So is a PDF: Claude gets it as it is, and the rules its first page, which
# poppler makes into a photo.
#
# The socket is for the group finance-web, like hledger-web's own.
# `journalctl -u 'receipt-reader@*'` has a line for each reading: which reader
# answered, how the two compare, or why it failed.
{ pkgs, pkgsUnstable, ... }:

let
  # English only: with every language, the default, it is a gigabyte larger.
  tesseract = pkgs.tesseract.override { enableLanguages = [ "eng" ]; };
in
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
      # Four and not two, as a reader that has given the rules' answer keeps
      # its place while it hears Claude out. A fifth at a time is hung up on,
      # which the client reports as a failure.
      MaxConnections = 4;
    };
  };

  systemd.services."receipt-reader@" = {
    description = "Read a receipt photo with Claude and with local rules";
    path = [ pkgsUnstable.claude-code tesseract pkgs.poppler-utils ];
    # A failed reading is told to the person at the form; it should not stay
    # in `systemctl --failed` as well.
    unitConfig.CollectMode = "inactive-or-failed";
    serviceConfig = {
      User = "artem";
      Environment = [ "HOME=/home/artem" "RECEIPT_MODEL=sonnet"
        # `on` lets a complete answer of the rules go out without waiting for
        # Claude; `shadow` always gives Claude's answer and logs what the rules
        # would have said; `off` leaves them out. In shadow until the journal
        # has shown how often the rules are right (Artem, 2026-12-30: collect
        # data first). With `on` their answer is marked as quick, and the form
        # then offers Claude's reading instead.
        "RECEIPT_RULES=shadow"
        "RECEIPT_RULES_PROGRAM=${./receipt-rules.py}"
      ];
      ExecStart = "${pkgs.python3}/bin/python3 ${./receipt-reader.py}";
      StandardInput = "socket";
      StandardOutput = "socket";
      StandardError = "journal";
      # The script stops Claude 25 s after the start, also when it only hears
      # Claude out, and the rules after 6 s, or 16 s with a PDF to render; this
      # is for a caller that never finishes its request, which would keep one of
      # the four places.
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
