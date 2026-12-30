#!/bin/bash
exec python3 -B "$(dirname "$(readlink -f "$0")")/tools/setup_boards.py" "$@"
