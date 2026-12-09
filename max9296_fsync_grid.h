#ifndef MAX9296_FSYNC_GRID_H
#define MAX9296_FSYNC_GRID_H

/* #120: next FSYNC grid point.  Plain arithmetic on nanosecond times, so the
 * host test (tests/max9296_fsync_grid_test.c) can check it.
 *
 * rise is the grid point this pulse belongs to, edge is when its rising edge
 * actually went out, period is the pulse period.  A pulse that is late by up
 * to period / 8 keeps the grid: the next point stays rise + period, so small
 * wake-up delays do not add up into a rate below fps.  A later pulse starts a
 * new grid at its own edge, so the next interval is never shorter than 7/8 of
 * the period -- keeping the grid after a long delay would put two rising edges
 * close together.  *rebased tells the caller which case it was. */
#define MAX9296_FSYNC_GRID_SLACK_DIV 8

static inline long long max9296_fsync_grid_next(long long rise, long long edge,
                                                long long period,
                                                int *rebased) {
  *rebased = edge - rise > period / MAX9296_FSYNC_GRID_SLACK_DIV;
  return (*rebased ? edge : rise) + period;
}

/* #120: how early the FSYNC thread wakes before a grid point, in ns.  It
 * sleeps until point - early and busy-waits the rest, so the rising edge does
 * not carry the timer wake-up delay (tens of us on the board).  Capped at
 * period / 8, the same slack the grid allows, so a large setting cannot make
 * the thread spin through most of a short period. */
static inline long long max9296_fsync_early_ns(unsigned int early_us,
                                               long long period) {
  long long early = (long long)early_us * 1000;
  long long cap = period / MAX9296_FSYNC_GRID_SLACK_DIV;

  return early < cap ? early : cap;
}

#endif
