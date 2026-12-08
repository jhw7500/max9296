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

int main(void) {
  test_small_jitter_keeps_the_rate();
  test_long_delay_never_gives_a_short_interval();
  test_boundary();
  if (failures)
    return EXIT_FAILURE;
  printf("PASS: max9296_fsync_grid\n");
  return EXIT_SUCCESS;
}
