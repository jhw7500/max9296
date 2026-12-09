#include "../max9296_fsync_grid.h"

#include <stdio.h>
#include <stdlib.h>

static int failures;

static void expect(int ok, const char *what) {
  if (!ok) {
    printf("FAIL: %s\n", what);
    failures++;
  }
}

/* Run n pulses whose rising edges go out late by late(i) after their grid
 * point, and return the shortest interval between two rising edges.  The
 * total time of the n pulses comes back in *span. */
static long long shortest_interval(long long period, int n,
                                   long long (*late)(int, long long),
                                   long long *span, int *rebases) {
  long long rise = 0, prev_edge = -1, shortest = -1, first_edge = 0;
  int i, rebased;

  *rebases = 0;
  for (i = 0; i < n; i++) {
    long long edge = rise + late(i, period);

    if (i == 0)
      first_edge = edge;
    if (prev_edge >= 0 && (shortest < 0 || edge - prev_edge < shortest))
      shortest = edge - prev_edge;
    prev_edge = edge;
    rise = max9296_fsync_grid_next(rise, edge, period, &rebased);
    *rebases += rebased;
  }
  *span = prev_edge - first_edge;
  return shortest;
}

static long long small_jitter(int i, long long period) {
  (void)period;
  return (i % 3) * 50000; /* 0, 50, 100 us */
}

static long long one_long_delay(int i, long long period) {
  /* Pulse 10 goes out late by period minus 1 ms: the case where keeping the
   * grid would put the next rising edge about 1 ms after this one. */
  return i == 10 ? period - 1000000 : 20000;
}

static void test_small_jitter_keeps_the_rate(void) {
  const long long period = 33333000; /* 30 fps */
  long long span;
  int rebases;
  long long shortest = shortest_interval(period, 301, small_jitter, &span,
                                         &rebases);

  /* 300 intervals in exactly 300 periods: the jitter did not add up. */
  expect(span == 300 * period + small_jitter(300, period) -
                     small_jitter(0, period),
         "small wake-up delays must not lower the pulse rate");
  expect(rebases == 0, "small wake-up delays must keep the grid");
  expect(shortest >= period - 100000, "jitter shortens an interval only by itself");
}

static void test_long_delay_never_gives_a_short_interval(void) {
  const long long periods[] = {33333000, 16666000, 8333000}; /* 30, 60, 120 */
  unsigned int k;

  for (k = 0; k < sizeof(periods) / sizeof(periods[0]); k++) {
    long long span;
    int rebases;
    long long shortest = shortest_interval(periods[k], 30, one_long_delay,
                                           &span, &rebases);

    expect(shortest >= periods[k] - periods[k] / MAX9296_FSYNC_GRID_SLACK_DIV,
           "an interval must not fall below 7/8 of the period");
    expect(rebases == 1, "the long delay must start a new grid exactly once");
  }
}

static void test_boundary(void) {
  const long long period = 8000000;
  int rebased;

  expect(max9296_fsync_grid_next(0, period / 8, period, &rebased) == period &&
             !rebased,
         "a delay of exactly period/8 keeps the grid");
  expect(max9296_fsync_grid_next(0, period / 8 + 1, period, &rebased) ==
                 period / 8 + 1 + period &&
             rebased,
         "a delay past period/8 starts the grid at the edge");
}

static void test_early_wake_is_capped(void) {
  const long long p30 = 33333000, p120 = 8333000;

  expect(max9296_fsync_early_ns(300, p30) == 300000 &&
             max9296_fsync_early_ns(300, p120) == 300000,
         "the default early wake is used as set at 30 and 120 fps");
  expect(max9296_fsync_early_ns(0, p30) == 0, "0 turns the early wake off");
  expect(max9296_fsync_early_ns(2000, p120) == p120 / 8,
         "an early wake longer than period/8 is cut to period/8");
  expect(max9296_fsync_early_ns(4294967295u, p30) == p30 / 8,
         "the largest setting does not overflow and is cut to period/8");
}

static void test_grid_start(void) {
  const long long p30 = 33333000, p60 = 16666000;

  expect(max9296_fsync_grid_start(5000, 0, 0, p30) == 5000,
         "no grid: the first pulse goes out now");
  /* Last edge at 0, stored point p30.  The thread was stopped 2 ms into its
   * low phase and the restarted thread runs at 3 ms. */
  expect(max9296_fsync_grid_start(3000000, p30, p30, p30) == p30,
         "a restarted thread waits for the stored grid point");
  expect(max9296_fsync_grid_start(p30 + 5000000, p30, p30, p30) == p30,
         "a stored point that has passed is kept: the edge is late against it");
  expect(max9296_fsync_grid_start(2 * p30, p30, p30, p30) == 2 * p30,
         "a stored point a whole period behind starts a new grid");
  /* The thread woke 300 us before the stored point and the fps changed. */
  expect(max9296_fsync_grid_start(p30 - 300000, p30, p30, p60) == p30,
         "a changed period keeps a stored point that is still ahead");
  expect(max9296_fsync_grid_start(p60 - 300000, p60, p60, p30) == p60,
         "a longer new period also keeps the stored point");
  expect(max9296_fsync_grid_start(p30 + 1000, p30, p30, p60) == p30 + 1000,
         "a changed period with the stored point passed pulses now");
}

/* The previous edge went out at 0 on a grid of old_period.  The next call
 * comes at now with period; return the time from the previous edge to the
 * next one (the thread's spin wait ends at the returned grid point). */
static long long first_interval(long long now, long long old_period,
                                long long period) {
  int rebased;
  long long next = max9296_fsync_grid_next(0, 0, old_period, &rebased);
  long long rise = max9296_fsync_grid_start(now, next, old_period, period);

  return rise > now ? rise : now;
}

static void test_restart_and_period_change_intervals(void) {
  const long long periods[] = {66666000, 33333000, 16666000, 8333000};
  unsigned int i, j;

  for (i = 0; i < 4; i++) {
    long long p = periods[i];
    long long t;

    /* Restart at any time inside the low phase (1 ms high, then low). */
    for (t = 1000000; t < p; t += 500000)
      expect(first_interval(t, p, p) >= p - p / MAX9296_FSYNC_GRID_SLACK_DIV,
             "after a thread restart an interval must not fall below 7/8");
    /* fps changes while the thread waits up to period/8 before the point. */
    for (j = 0; j < 4; j++) {
      long long early = p / MAX9296_FSYNC_GRID_SLACK_DIV;

      expect(first_interval(p - early, p, periods[j]) >= p,
             "after a period change the first edge waits for the old grid point");
    }
  }
}

int main(void) {
  test_small_jitter_keeps_the_rate();
  test_long_delay_never_gives_a_short_interval();
  test_boundary();
  test_early_wake_is_capped();
  test_grid_start();
  test_restart_and_period_change_intervals();
  if (failures)
    return EXIT_FAILURE;
  printf("PASS: max9296_fsync_grid\n");
  return EXIT_SUCCESS;
}
