#!/usr/bin/env bash
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
test_binary=$(mktemp)
trap 'rm -f "$test_binary"' EXIT
"${CC:-cc}" -DWRITER_TEST -std=c11 -O2 -Wall -Wextra -Werror \
    -I"$here" "$here/writer.c" "$here/tests/test_writer.c" -o "$test_binary"
"$test_binary"
python3 -m unittest discover -s "$here/tests" -p 'test_*.py' -v
