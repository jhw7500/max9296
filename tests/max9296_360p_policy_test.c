#include "../max9296_360p_policy.h"

#include <stdio.h>

#ifndef MAX9296_360P_EXPECTED_MAX_FPS
#define MAX9296_360P_EXPECTED_MAX_FPS 120U
#endif

#ifndef MAX9296_HD_EXPECTED_MAX_FPS
#define MAX9296_HD_EXPECTED_MAX_FPS 100U
#endif

static unsigned int checks;
static unsigned int failures;

#define CHECK(_condition)                                                   \
  do {                                                                      \
    checks++;                                                               \
    if (!(_condition)) {                                                    \
      fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #_condition); \
      failures++;                                                           \
    }                                                                       \
  } while (0)

static void test_sensor_mode_preserves_unowned_bits(void) {
  CHECK(MAX9296_360P_SENSOR_MODE_KEEP == 0xffU);
  CHECK(max9296_preview_sensor_mode(0xc5eaU, 2U, 5U) == 0xe5e5U);
  CHECK(max9296_preview_sensor_mode(0xffffU, 0U, 0U) == 0xcff0U);
}

static void test_high_fps_policy_uses_fixed8_values(void) {
  CHECK(MAX9296_360P_MAX_FPS == MAX9296_360P_EXPECTED_MAX_FPS);
  CHECK(max9296_preview_uses_high_fps(30U) == 0U);
  CHECK(max9296_preview_uses_high_fps(31U) == 1U);
  CHECK(max9296_preview_uses_high_fps(120U) == 1U);
  /* 121 is past the AR0234 rating, the hard ceiling (#122). */
  CHECK(max9296_preview_uses_high_fps(121U) == 0U);
  CHECK(max9296_preview_uses_high_fps(MAX9296_FPS_HARD_MAX) == 1U);
  CHECK(max9296_preview_uses_high_fps(MAX9296_FPS_HARD_MAX + 1U) == 0U);
  CHECK(max9296_preview_uses_high_fps(0U) == 0U);
  CHECK(max9296_preview_max_fps_fixed8(31U) == 0x1f00U);
  CHECK(max9296_preview_max_fps_fixed8(60U) == 0x3c00U);
  CHECK(max9296_preview_max_fps_fixed8(120U) == 0x7800U);
}

/*
 * max9296 #82.  This is one of the two fps footprints a hardware identity
 * compares, not the whole of it -- the cached-exposure seed route is the other
 * and is covered by tests/max9296_exposure_policy_test.c.  Rates that program
 * no preview ceiling must agree on this axis.
 */
static void test_programmed_max_fps_models_the_preview_ceiling(void) {
  /* Outside the 640x360 window nothing is derived from fps, so a cadence
   * change there is the same programmed hardware. */
  CHECK(max9296_preview_programmed_max_fps(2560U, 720U, 15U) ==
        max9296_preview_programmed_max_fps(2560U, 720U, 20U));
  CHECK(max9296_preview_programmed_max_fps(1280U, 720U, 60U) == 0U);
  CHECK(max9296_preview_programmed_max_fps(1920U, 1080U, 30U) == 0U);

  /* At or below the window, and at or past the hard ceiling, the register is
   * left untouched. */
  CHECK(max9296_preview_programmed_max_fps(640U, 360U, 20U) == 0U);
  CHECK(max9296_preview_programmed_max_fps(640U, 360U, 30U) == 0U);
  CHECK(max9296_preview_programmed_max_fps(640U, 360U,
                                           MAX9296_FPS_HARD_MAX + 1U) == 0U);

  /* Inside the window the exact rate is encoded.  The window is bounded by the
   * hard ceiling, not by the mode table max_fps, so it holds in the
   * qualification and the restricted build alike. */
  CHECK(max9296_preview_programmed_max_fps(640U, 360U, 120U) ==
        max9296_preview_max_fps_fixed8(120U));
  CHECK(max9296_preview_programmed_max_fps(640U, 360U, 121U) == 0U);
  CHECK(max9296_preview_programmed_max_fps(640U, 360U, MAX9296_FPS_HARD_MAX) ==
        max9296_preview_max_fps_fixed8(MAX9296_FPS_HARD_MAX));

  /* Entering, leaving and moving within the window are each a different
   * programmed hardware. */
  CHECK(max9296_preview_programmed_max_fps(640U, 360U, 120U) !=
        max9296_preview_programmed_max_fps(640U, 360U, 20U));
  CHECK(max9296_preview_programmed_max_fps(640U, 360U, 20U) !=
        max9296_preview_programmed_max_fps(640U, 360U, 120U));
  CHECK(max9296_preview_programmed_max_fps(640U, 360U, 120U) !=
        max9296_preview_programmed_max_fps(640U, 360U, 119U));

  /* What a raw stored width costs: the dual 640x360 mode stores the combined
   * 1280, and every rate then derives 0, which is what made two in-window rates
   * compare equal in the #82 round-1 blocker.
   *
   * This does NOT trap that blocker, despite what this comment used to claim.
   * The halving lives in max9296_fingerprint_preview_max_fps(), static in
   * max9296.c and unreachable from a standalone C test, so deleting it leaves
   * every check in this file green.  Verified by deleting it and running this
   * file: the summary line below still reports 0 failures, in both the default
   * and the restricted build, while the identity test fails.  (The count on
   * that line is a runtime total, not the number of CHECK statements here --
   * the one inside the fps loop accounts for most of it.)
   * tests/max9296_fingerprint_identity_test.py compiles that function and is
   * what actually holds it (#84). */
  CHECK(max9296_preview_programmed_max_fps(1280U, 360U, 60U) == 0U);
  CHECK(max9296_preview_programmed_max_fps(1280U, 360U, 120U) == 0U);
  CHECK(max9296_preview_programmed_max_fps(1280U, 360U, 200U) == 0U);
  CHECK(max9296_preview_programmed_max_fps(640U, 360U, 120U) !=
        max9296_preview_programmed_max_fps(1280U, 360U, 120U));
}

static void test_only_360p_exposes_the_high_fps_policy(void) {
  CHECK(MAX9296_HD_MAX_FPS == MAX9296_HD_EXPECTED_MAX_FPS);
  CHECK(max9296_mode_max_fps(1920U, 1080U) == 30U);
  CHECK(max9296_mode_max_fps(3840U, 1080U) == 30U);
  CHECK(max9296_mode_max_fps(1280U, 720U) == MAX9296_HD_EXPECTED_MAX_FPS);
  CHECK(max9296_mode_max_fps(2560U, 720U) == MAX9296_HD_EXPECTED_MAX_FPS);
  CHECK(max9296_mode_max_fps(640U, 360U) ==
        MAX9296_360P_EXPECTED_MAX_FPS);
  CHECK(max9296_mode_max_fps(1280U, 360U) ==
        MAX9296_360P_EXPECTED_MAX_FPS);
  CHECK(max9296_mode_max_fps(640U, 480U) == 0U);

  CHECK(max9296_preview_sensor_mode_override(1920U, 1080U) ==
        MAX9296_360P_SENSOR_MODE_KEEP);
  CHECK(max9296_preview_sensor_mode_override(1280U, 720U) ==
        MAX9296_360P_SENSOR_MODE_KEEP);
  CHECK(max9296_preview_sensor_mode_override(640U, 360U) ==
        MAX9296_360P_SENSOR_MODE);

  /* Raising the HD negotiation ceiling must not pull HD into the 640x360
   * high-fps preview path: that path stays gated on the output size. */
  CHECK(max9296_preview_output_uses_high_fps(1280U, 720U, 31U) == 0U);
  CHECK(max9296_preview_output_uses_high_fps(1280U, 720U, 60U) == 0U);
  CHECK(max9296_preview_output_uses_high_fps(2560U, 720U, 60U) == 0U);
  CHECK(max9296_preview_output_uses_high_fps(640U, 360U, 30U) == 0U);
  CHECK(max9296_preview_output_uses_high_fps(640U, 360U, 31U) == 1U);
  CHECK(max9296_preview_output_uses_high_fps(640U, 360U, 120U) == 1U);
  CHECK(max9296_preview_output_uses_high_fps(640U, 360U, 121U) == 0U);
  CHECK(max9296_preview_output_uses_high_fps(640U, 360U,
                                             MAX9296_FPS_HARD_MAX) == 1U);
  CHECK(max9296_preview_output_uses_high_fps(640U, 360U,
                                             MAX9296_FPS_HARD_MAX + 1U) == 0U);
  CHECK(max9296_preview_output_uses_high_fps(1280U, 360U, 60U) == 0U);
}

static void test_high_fps_manual_exposure_warns_without_rejection(void) {
  CHECK(max9296_exposure_policy_decision(0U, 120U, 30U) ==
        MAX9296_EXPOSURE_POLICY_INVALID);
  CHECK(max9296_exposure_policy_decision(121U, 120U, 30U) ==
        MAX9296_EXPOSURE_POLICY_INVALID);
  CHECK(max9296_exposure_policy_decision(MAX9296_FPS_HARD_MAX, 120U, 30U) ==
        MAX9296_EXPOSURE_POLICY_WARN);
  CHECK(max9296_exposure_policy_decision(MAX9296_FPS_HARD_MAX + 1U, 120U,
                                         30U) ==
        MAX9296_EXPOSURE_POLICY_INVALID);
  CHECK(max9296_exposure_policy_decision(30U, 0U, 30U) ==
        MAX9296_EXPOSURE_POLICY_INVALID);
  CHECK(max9296_exposure_policy_decision(30U, 120U, 0U) ==
        MAX9296_EXPOSURE_POLICY_INVALID);
  CHECK(max9296_exposure_policy_decision(30U, 120U, 30U) ==
        MAX9296_EXPOSURE_POLICY_ALLOW);
  CHECK(max9296_exposure_policy_decision(31U, 120U, 30U) ==
        MAX9296_EXPOSURE_POLICY_WARN);
  CHECK(max9296_exposure_policy_decision(120U, 120U, 30U) ==
        MAX9296_EXPOSURE_POLICY_WARN);
  CHECK(max9296_exposure_frame_period_us(120U) == 8333U);
}

static void test_fps_request_policy_is_exhaustive(void) {
  static const unsigned int mode_max[] = {30U, 60U, 120U};
  unsigned int index;
  unsigned int fps;

  for (index = 0; index < sizeof(mode_max) / sizeof(mode_max[0]); index++) {
    for (fps = 0U; fps <= 255U; fps++) {
      enum max9296_fps_request_result expected;

      if (!fps || fps > MAX9296_FPS_HARD_MAX)
        expected = MAX9296_FPS_REQUEST_REJECT;
      else if (fps > mode_max[index])
        expected = MAX9296_FPS_REQUEST_WARN;
      else
        expected = MAX9296_FPS_REQUEST_ALLOW;
      CHECK(max9296_fps_request_policy(fps, mode_max[index]) == expected);
    }
  }
  CHECK(MAX9296_FPS_HARD_MAX == 120U);
  CHECK(max9296_fps_request_policy(30U, 0U) == MAX9296_FPS_REQUEST_REJECT);
  CHECK(max9296_fps_request_policy(0U, 0U) == MAX9296_FPS_REQUEST_REJECT);
}

/* #133: the 720p mode-table ceiling is where the over-mode-max warning
 * starts.  Requests up to it are qualified, the rest up to the hard ceiling
 * warn, and anything above that is rejected.  With the ceiling back at 60,
 * 61..100 become warnings and this fails. */
static void test_hd_request_window_follows_the_mode_table(void) {
  static const unsigned int widths[] = {1280U, 2560U};
  unsigned int index;
  unsigned int fps;

  for (index = 0; index < sizeof(widths) / sizeof(widths[0]); index++) {
    unsigned int mode_max = max9296_mode_max_fps(widths[index], 720U);

    CHECK(mode_max == MAX9296_HD_EXPECTED_MAX_FPS);
    for (fps = 1U; fps <= MAX9296_FPS_HARD_MAX + 1U; fps++) {
      enum max9296_fps_request_result expected;

      if (fps > MAX9296_FPS_HARD_MAX)
        expected = MAX9296_FPS_REQUEST_REJECT;
      else if (fps > MAX9296_HD_EXPECTED_MAX_FPS)
        expected = MAX9296_FPS_REQUEST_WARN;
      else
        expected = MAX9296_FPS_REQUEST_ALLOW;
      CHECK(max9296_fps_request_policy(fps, mode_max) == expected);
    }
  }
}

static void test_full_fov_roi_is_normalized(void) {
  CHECK(MAX9296_PREVIEW_ROI_X0 == 0x0000U);
  CHECK(MAX9296_PREVIEW_ROI_Y0 == 0x0000U);
  CHECK(MAX9296_PREVIEW_ROI_X1 == 0x4000U);
  CHECK(MAX9296_PREVIEW_ROI_Y1 == 0x4000U);
  CHECK(MAX9296_PREVIEW_ASPECT == 0x1000U);
}

/*
 * Without the trigger_no_skip module parameter (#120, which writes 0x6112 = 0
 * for every mode, fixed at load) the 0x2020 / 0x6112 writes happen only while
 * max9296_preview_output_uses_high_fps() holds, and nothing writes a default
 * back when it stops holding.  That is safe inside one board-power epoch only
 * because a transition across the window cannot reach the hardware: the
 * programmed ceiling that max9296_fingerprint_preview_max_fps() compares is
 * zero exactly when the predicate is false and non-zero exactly when it is
 * true, so two fingerprints that compare equal always agree on the predicate
 * and the crossing is refused with -ESTALE before any register is touched.
 *
 * Exhaustive over every mode's output geometry and every rate up to the hard
 * ceiling (the window no longer follows the mode table max_fps), so the
 * claim is not an argument about where the boundaries happen to sit.
 */
static void test_programmed_ceiling_carries_the_predicate(void) {
  static const struct {
    unsigned int width, height, max_fps;
  } outputs[] = {
      {1280U, 720U, MAX9296_HD_MAX_FPS},   /* 2560x720 dual, per channel */
      {1280U, 720U, MAX9296_HD_MAX_FPS},   /* 1280x720 single */
      {1920U, 1080U, 30U},                 /* 3840x1080 dual, per channel */
      {1920U, 1080U, 30U},                 /* 1920x1080 single */
      {640U, 360U, MAX9296_360P_MAX_FPS},  /* 1280x360 dual, per channel */
      {640U, 360U, MAX9296_360P_MAX_FPS},  /* 640x360 single */
  };
  unsigned int index;

  for (index = 0; index < sizeof(outputs) / sizeof(outputs[0]); index++) {
    unsigned int fps;

    for (fps = 1U; fps <= MAX9296_FPS_HARD_MAX; fps++) {
      unsigned int high = max9296_preview_output_uses_high_fps(
          outputs[index].width, outputs[index].height, fps);
      unsigned int programmed = max9296_preview_programmed_max_fps(
          outputs[index].width, outputs[index].height, fps);

      /* Both directions: a zero ceiling cannot hide a true predicate, and a
       * non-zero one cannot hide a false predicate. */
      CHECK(high ? programmed != 0U : programmed == 0U);
    }
  }
}

int main(void) {
  test_programmed_ceiling_carries_the_predicate();
  test_sensor_mode_preserves_unowned_bits();
  test_high_fps_policy_uses_fixed8_values();
  test_programmed_max_fps_models_the_preview_ceiling();
  test_only_360p_exposes_the_high_fps_policy();
  test_high_fps_manual_exposure_warns_without_rejection();
  test_fps_request_policy_is_exhaustive();
  test_hd_request_window_follows_the_mode_table();
  test_full_fov_roi_is_normalized();

  printf("max9296 360p policy: %u checks, %u failures -> %s\n", checks,
         failures, failures ? "FAILED" : "PASSED");
  return failures ? 1 : 0;
}
