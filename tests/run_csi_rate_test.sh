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
# #128: 0x0331 행이 없는 표에 더하는 0x0331 쓰기는 그 표의 0x0320 쓰기 뒤에
# 온다.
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
# #128: 0x0331 행이 없는 표는 0x0320 행 뒤에 0x0331 을 받는다.
table_check = body.find("max9296_csi_rate_adds_timing(")
if table_check < 0 or table_check > call:
    sys.exit("FAIL: max9296_load_regs() does not decide the added 0x0331 write before mapping")
added = body.find("max9296_csi_rate_added_timing(")
if added < 0 or added < write:
    sys.exit("FAIL: max9296_load_regs() does not write the added 0x0331 after the table write")
added_block = body[body.rfind("if (add_timing", 0, added):added]
if "reg_addr == MAX9296_REG_CSI_RATE" not in added_block or "slave_addr == 0x00" not in added_block:
    sys.exit("FAIL: the added 0x0331 write is not tied to the deserializer 0x0320 row")
if "maxim_ops_i2c_write(" not in body[added:added + 400] or "MAX9296_REG_DATA_LANE_HS_TIMING" not in body[added:added + 400]:
    sys.exit("FAIL: the added 0x0331 value is not written to 0x0331")
if not re.search(r"module_param\(csi_rate,\s*int,\s*0444\)", src):
    sys.exit("FAIL: csi_rate is not a load-time int module parameter")
print("PASS: max9296_load_regs maps csi_rate before each deserializer write")

# csi_rate=10 이 바꾸는 모드 표. 제품 2채널 표는 역직렬화기에 0x0320 과 0x0331 을
# 모두 써야 하고, 0x0331 없이 0x0320 만 쓰는 표는 0x0320 뒤에 0x0331 이 더해진다
# (#128). 주석 처리된 행은 세지 않고, 16진 값은 0X 로도 쓸 수 있다.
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
single = [n for n, (rate_row, timing_row) in tables.items() if rate_row and not timing_row]
if sorted(single) != ["max9296_init_setting_720p_30fps_L", "max9296_init_setting_720p_30fps_R"]:
    sys.exit(f"FAIL: expected the two single-channel tables to write 0x0320 without 0x0331, got {sorted(single)}")
for name, (rate_row, timing_row) in sorted(tables.items()):
    how = "maps 0x0320 and 0x0331" if timing_row else ("maps 0x0320 and adds 0x0331" if rate_row else "writes neither")
    print(f"  {name}: 0x0320={'y' if rate_row else 'n'} 0x0331={'y' if timing_row else 'n'} -> csi_rate=10 {how}")
print("PASS: csi_rate=10 applies to the dual-channel table and adds 0x0331 to the single-channel tables")
PY
