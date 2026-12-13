#include "../max9296_csi_rate.h"

#include <stdio.h>

static int failures;

static void expect(int ok, const char *what) {
  if (!ok) {
    printf("FAIL: %s\n", what);
    failures++;
  }
}

int main(void) {
  /* Rate 0 (default) keeps every table value. */
  expect(max9296_csi_rate_value(0, 0x0320, 0x24) == 0x24,
         "rate 0 keeps the table 0x0320 value");
  expect(max9296_csi_rate_value(0, 0x0331, 0xF0) == 0xF0,
         "rate 0 keeps the table 0x0331 value");
  expect(max9296_csi_rate_value(0, 0x031D, 0xEF) == 0xEF,
         "rate 0 keeps other registers");

  /* Rate 10: CSI output 1000 Mbps per lane, data lane bits 7:6 = 10. */
  expect(max9296_csi_rate_value(10, 0x0320, 0x24) == 0x2a,
         "rate 10 writes 0x0320 = 0x2a");
  expect(max9296_csi_rate_value(10, 0x0331, 0xF0) == 0xA0,
         "rate 10 writes 0x0331 = 0xA0");
  expect(((max9296_csi_rate_value(10, 0x0331, 0xF0) >> 6) & 0x3) == 0x2,
         "rate 10 sets 0x0331 bits 7:6 to 10");
  expect(max9296_csi_rate_value(10, 0x0331, 0xF5) == 0xA5,
         "rate 10 keeps 0x0331 bits 3:0 of the table value");
  expect(max9296_csi_rate_value(10, 0x0331, 0x3F) == 0xAF,
         "rate 10 replaces 0x0331 bits 7:4 whatever the table holds");
  expect(max9296_csi_rate_value(10, 0x031D, 0xEF) == 0xEF,
         "rate 10 keeps 0x031D");
  expect(max9296_csi_rate_value(10, 0x0330, 0x04) == 0x04,
         "rate 10 keeps 0x0330");

  /* #128: rate 10 also applies to a table without a 0x0331 row; the driver
   * writes 0x0331 = 0xA0 after that table's 0x0320 row. */
  expect(max9296_csi_rate_adds_timing(10, 0),
         "rate 10 adds 0x0331 for a table without 0x0331");
  expect(!max9296_csi_rate_adds_timing(10, 1),
         "rate 10 adds nothing for a table that writes 0x0331");
  expect(!max9296_csi_rate_adds_timing(0, 0), "rate 0 adds nothing");
  expect(!max9296_csi_rate_adds_timing(0, 1),
         "rate 0 adds nothing for a table that writes 0x0331");
  expect(max9296_csi_rate_added_timing(10) == 0xA0,
         "rate 10 adds 0x0331 = 0xA0, as the dual-channel table gets");

  /* Only 0 and 10 are supported; the driver treats the rest as 0. */
  expect(max9296_csi_rate_supported(0), "0 is supported");
  expect(max9296_csi_rate_supported(10), "10 is supported");
  expect(!max9296_csi_rate_supported(12), "12 is not supported");
  expect(!max9296_csi_rate_supported(1), "1 is not supported");
  expect(!max9296_csi_rate_supported(-1), "-1 is not supported");

  if (failures)
    return 1;
  printf("PASS: max9296 csi_rate mapping\n");
  return 0;
}
