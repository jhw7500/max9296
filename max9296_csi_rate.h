#ifndef MAX9296_CSI_RATE_H
#define MAX9296_CSI_RATE_H

/* #126: deserializer CSI output rate.  Plain integer mapping, so the host test
 * (tests/max9296_csi_rate_test.c) can check it.
 *
 * Rate 0 keeps every value of the mode table.  Rate 10 sets the CSI output to
 * 1000 Mbps per lane (0x0320 = 0x2a) and sets 0x0331 bits 7:4 to 1010 (data
 * lane bits 7:6 = 10), keeping bits 3:0 of the table value; the dual-channel
 * table writes 0xF0, so the result is 0xA0.  On the reference board with both
 * i.MX CSI receivers at 266 MHz and ISP firmware 450c, a stream started at
 * 1000 with bits 7:6 = 10 came up with both ports clean 32 times out of 32,
 * and with bits 7:6 = 11 (the table value) it showed receiver errors 12 times
 * out of 12.  Bits 5:4 made no difference.  Logs and scripts:
 * artifacts/board-20261211-issue126/.  Only these two rates are supported;
 * the caller treats any other value as 0.
 *
 * A mode table without a 0x0331 row on the deserializer (the single-channel
 * tables) would otherwise raise the output rate and leave 0x0331 at whatever
 * an earlier load or the power-on default left.  At rate 10 the driver
 * therefore writes 0x0331 right after the table's 0x0320 row, with bits 3:0 = 0
 * as in the dual-channel table, so it gets the same 0xA0
 * (max9296_csi_rate_adds_timing(), max9296_csi_rate_added_timing()).  On the
 * reference board (two cameras, one per deserializer, single-channel table,
 * receivers at 266 MHz) 0x0320 = 0x2a with 0x0331 left at 0x00 delivered
 * frames with receiver errors, and writing 0x0331 = 0xA0 stopped them (#128,
 * artifacts/board-20261213-issue128/). */
#define MAX9296_CSI_RATE_TABLE 0
#define MAX9296_CSI_RATE_1000 10

#define MAX9296_REG_CSI_RATE 0x0320
#define MAX9296_REG_DATA_LANE_HS_TIMING 0x0331

static inline int max9296_csi_rate_supported(int rate) {
  return rate == MAX9296_CSI_RATE_TABLE || rate == MAX9296_CSI_RATE_1000;
}

/* Whether a load at rate rate must write 0x0331 after the table's 0x0320 row:
 * only at rate 10 and only for a table that does not write 0x0331 on the
 * deserializer (table_writes_timing == 0). */
static inline int max9296_csi_rate_adds_timing(int rate, int table_writes_timing) {
  return rate == MAX9296_CSI_RATE_1000 && !table_writes_timing;
}

/* Value to write to deserializer register reg, whose mode-table value is val,
 * at CSI rate rate.  Only for deserializer (slave 0x00) entries. */
static inline unsigned int max9296_csi_rate_value(int rate, unsigned int reg,
                                                  unsigned int val) {
  if (rate != MAX9296_CSI_RATE_1000)
    return val;
  if (reg == MAX9296_REG_CSI_RATE)
    return 0x20 | MAX9296_CSI_RATE_1000;
  if (reg == MAX9296_REG_DATA_LANE_HS_TIMING)
    return (val & 0x0F) | 0xA0;
  return val;
}

/* 0x0331 value written after 0x0320 for a table without a 0x0331 row:
 * bits 3:0 = 0, as in the dual-channel table value 0xF0. */
static inline unsigned int max9296_csi_rate_added_timing(int rate) {
  return max9296_csi_rate_value(rate, MAX9296_REG_DATA_LANE_HS_TIMING, 0x00);
}

#endif
