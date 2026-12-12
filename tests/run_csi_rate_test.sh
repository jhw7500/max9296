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
table_check = body.find("max9296_csi_rate_for_table(")
if table_check < 0 or table_check > call:
    sys.exit("FAIL: max9296_load_regs() does not limit csi_rate to tables that write 0x0331 before mapping")
if not re.search(r"module_param\(csi_rate,\s*int,\s*0444\)", src):
    sys.exit("FAIL: csi_rate is not a load-time int module parameter")
print("PASS: max9296_load_regs maps csi_rate before each deserializer write")

# Which mode tables csi_rate=10 changes.  The product dual-channel table must
# write both 0x0320 and 0x0331 on the deserializer; a table that writes 0x0320
# without 0x0331 keeps its own values.  Commented-out rows do not count and
# hex literals may be written 0X.
code = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
code = re.sub(r"//[^\n]*", "", code)
tables = {}
for m in re.finditer(r"static const struct reg_value (max9296_init_setting_\w+)\[\]\s*=\s*\{(.*?)\};",
                     code, re.S):
    rows = re.findall(r"\{\s*(0[xX][0-9A-Fa-f]+)\s*,\s*(0[xX][0-9A-Fa-f]+)\s*,\s*\d+\s*,\s*(0[xX][0-9A-Fa-f]+)",
                      m.group(2))
    regs = {int(r, 16) for s, r, _ in rows if int(s, 16) == 0}
    tables[m.group(1)] = (0x0320 in regs, 0x0331 in regs)
dual = "max9296_init_setting_1080p_crop_720p_2ch_30fps"
if tables.get(dual) != (True, True):
    sys.exit(f"FAIL: {dual} must write deserializer 0x0320 and 0x0331, got {tables.get(dual)}")
for name, (rate_row, timing_row) in sorted(tables.items()):
    print(f"  {name}: 0x0320={'y' if rate_row else 'n'} 0x0331={'y' if timing_row else 'n'}"
          f" -> csi_rate=10 {'applies' if timing_row else 'keeps the table'}")
print("PASS: csi_rate=10 applies to the dual-channel table and leaves tables without 0x0331 alone")
PY
