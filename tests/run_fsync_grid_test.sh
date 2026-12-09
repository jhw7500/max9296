#!/bin/bash
set -Eeuo pipefail

repo_dir=$(cd "$(dirname "$0")/.." && pwd)
test_bin=$(mktemp /tmp/test-max9296-fsync-grid.XXXXXX)

cleanup()
{
    rm -f "$test_bin"
}
trap cleanup EXIT

cc -std=c11 -Wall -Wextra -Werror \
    "$repo_dir/tests/max9296_fsync_grid_test.c" \
    -o "$test_bin"

"$test_bin"

# #120: the FSYNC thread must not clear the stored grid when it starts, or a
# restarted thread pulses ahead of the grid point; only a refused pulse clears
# it (max9296_fsync_pulse_current()).
clears=$(grep -c 'fsync_grid_period_ns = 0' "$repo_dir/max9296.c" || true)
if [ "$clears" != 1 ]; then
    echo "FAIL: max9296.c clears the FSYNC grid in $clears places (expected 1: the refused pulse)"
    exit 1
fi
echo "PASS: max9296 FSYNC grid is cleared only by a refused pulse"
