#!/bin/bash
set -Eeuo pipefail

repo_dir=$(cd "$(dirname "$0")/.." && pwd)
test_bin=$(mktemp /tmp/test-max9296-csi-rate.XXXXXX)

cleanup()
{
    rm -f "$test_bin"
}
trap cleanup EXIT

cc -std=c11 -Wall -Wextra -Werror \
    "$repo_dir/tests/max9296_csi_rate_test.c" \
    -o "$test_bin"

"$test_bin"

# #126: the mapping only matters if max9296_load_regs() applies it to every
# deserializer table entry before the i2c write, and nothing else maps it.
python3 - "$repo_dir/max9296.c" <<'PY'
import re
import sys

src = open(sys.argv[1], encoding="utf-8").read()
calls = len(re.findall(r"\bmax9296_csi_rate_value\(", src))
if calls != 1:
    sys.exit(f"FAIL: max9296.c maps csi_rate in {calls} places (expected 1)")
start = src.index("static int max9296_load_regs(")
end = src.index("\n}\n", start)
body = src[start:end]
call = body.find("max9296_csi_rate_value(")
write = body.find("maxim_ops_i2c_write(")
if call < 0:
    sys.exit("FAIL: max9296_load_regs() does not map csi_rate")
if write < 0 or call > write:
    sys.exit("FAIL: max9296_load_regs() maps csi_rate after the i2c write")
if "slave_addr == 0x00" not in body[:call]:
    sys.exit("FAIL: csi_rate mapping is not limited to the deserializer (slave 0x00)")
if not re.search(r"module_param\(csi_rate,\s*int,\s*0444\)", src):
    sys.exit("FAIL: csi_rate is not a load-time int module parameter")
print("PASS: max9296_load_regs maps csi_rate before each deserializer write")
PY
