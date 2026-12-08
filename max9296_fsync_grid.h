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

#endif
