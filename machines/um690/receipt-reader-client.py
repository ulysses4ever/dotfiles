"""Pass a receipt-reading request on to the receipt-reader unit's socket.

hledger-web's --receipt-reader command on um690: stdin goes to the socket, the
reply to stdout. The family's site is sealed off from the network and from
Claude's login; this socket is all it needs. An empty reply is how a failed
reading, or one too many at a time, shows here: exit 1. The reasons are in
`journalctl -u 'receipt-reader@*'`. An argument names another socket.
"""

import shutil
import socket
import sys

SOCKET = "/run/receipt-reader/reader.sock"


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else SOCKET
    try:
        with socket.socket(socket.AF_UNIX) as reader:
            reader.connect(path)
            with reader.makefile("rwb") as stream:
                shutil.copyfileobj(sys.stdin.buffer, stream)
                stream.flush()
                reader.shutdown(socket.SHUT_WR)
                reply = stream.read()
    except OSError as e:
        print(f"receipt-reader-client: {e}", file=sys.stderr)
        return 1
    if not reply:
        print("receipt-reader-client: the reader gave no answer", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(reply)
    return 0


if __name__ == "__main__":
    sys.exit(main())
