# hledger-web-start.sh READER HLEDGER-WEB [ARG...]: become HLEDGER-WEB with
# those arguments, and with --receipt-reader=READER after them if that build
# knows the option. An older build, after a rollback or from the flake's pin,
# would refuse to start with it; without it only the camera button is missing.
reader=$1 web=$2
shift 2
if ! help=$("$web" --help 2>/dev/null) || [ -z "$help" ]; then
  echo "hledger-web-start: no help from $web, so starting without the receipt reader" >&2
elif [[ $help == *--receipt-reader* ]]; then
  set -- "$@" "--receipt-reader=$reader"
else
  echo "hledger-web-start: $web has no --receipt-reader, so starting without it" >&2
fi
exec "$web" "$@"
