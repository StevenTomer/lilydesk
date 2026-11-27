#!/bin/sh
# Run lilydesk from the source tree.
here=$(dirname "$(readlink -f "$0")")
exec "$here/.venv/bin/python" -m lilydesk "$@"
