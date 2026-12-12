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
 * Rate 10 applies only to a mode table that writes 0x0331 on the
 * deserializer (max9296_csi_rate_for_table()).  For a table without that row
 * it would raise the output rate and leave 0x0331 at whatever an earlier load
 * or the power-on default left, a combination never measured on the board, so
 * such a table keeps all of its own values. */
#define MAX9296_CSI_RATE_TABLE 0
#define MAX9296_CSI_RATE_1000 10

#define MAX9296_REG_CSI_RATE 0x0320
#define MAX9296_REG_DATA_LANE_HS_TIMING 0x0331

static inline int max9296_csi_rate_supported(int rate) {
  return rate == MAX9296_CSI_RATE_TABLE || rate == MAX9296_CSI_RATE_1000;
}

/* Rate to use for one mode table: rate 10 falls back to 0 when the table does
 * not write 0x0331 on the deserializer (table_writes_timing == 0). */
static inline int max9296_csi_rate_for_table(int rate, int table_writes_timing) {
  if (rate == MAX9296_CSI_RATE_1000 && !table_writes_timing)
    return MAX9296_CSI_RATE_TABLE;
  return rate;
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

#endif
