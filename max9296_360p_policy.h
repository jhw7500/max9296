#ifndef MAX9296_360P_POLICY_H
#define MAX9296_360P_POLICY_H

#define MAX9296_360P_SENSOR_MODE_KEEP 0xffU

/* AR0234 is rated for 120 fps, so the normal 640x360 policy must not impose
 * a lower negotiation ceiling.  End-to-end qualification of the current
 * KEEP/FHD-readout path measured 113-115 fps at a 120 fps request.  120 is the
 * mode table ceiling, not a guaranteed delivered cadence, and it is also
 * MAX9296_FPS_HARD_MAX: 640x360 has no over-max warning window, and
 * enumeration advertises 1..120 for every mode.
 * Manual exposure above the qualified 30 fps range is allowed for
 * characterization, but callers must warn before issuing the register write. */
#ifndef MAX9296_360P_MAX_FPS
#define MAX9296_360P_MAX_FPS 120U
#endif

/* The AP1302 firmware uses a different sensor line time per resolution mode:
 * 720p runs an 11.87 us line time while 1080p runs a 30 fps-class 26.27 us
 * one.  (Re-measured 2026-09-21 from AR0234 LINE_LENGTH_PCK / 90 MHz: 720p =
 * 1068 -> 11.867 us, 1080p = 2364 -> 26.267 us.  This comment previously said
 * 14.80 us for 720p.  That figure is not wrong; it is the value with the
 * 1.25x digital crop applied (dz=125), which shrinks the sensor readout window
 * to 1536x864 so the AP1302 stretches the line to keep the ~12.8 ms frame
 * readout, giving LINE_LENGTH_PCK 1332.  Reproduced register-for-register on
 * this driver and cross-checked against a board running a pre-1108e57 driver
 * that applies the crop unconditionally.  Crop is gated behind crop_enable
 * (default off) since 1108e57, so a default build reads 1920x1080 and gets
 * 11.867 us.  Note a cropped build's exposure floor rises to 29.6 us.
 * The driver never writes R0x201C and
 * tests/max9296_360p_zoom_exposure_test.py pins it automatic, so a
 * qualification build always sees 11.867 us -- faster than 14.80, so the 60
 * fps ceiling measured on that firmware held with more margin, not less.  See
 * docs/exposure-limits.md section 2.3.)
 * Board measurement recorded 1280x720 delivering 54.0-55.5 fps
 * at a 60 fps request with no firmware, driver or DTS change, so the previous
 * 30 fps ceiling was a driver-side limit rather than a hardware one.
 * Those 720p figures predate the AP1302 firmware the package ships since
 * 1.0.0.13 (450c).  Re-measured on .4 on 2026-12-14 (#133) with that package:
 * 4 channels as two 2560x720 pairs, H.265 2048 kbps, auto exposure, one 240 s
 * app trace per point.  60 / 80 / 90 / 95 / 100 fps requests delivered 59.99 /
 * 79.9 / 89.7 / 94.4 / 98.7 fps, skipping 0.03 / 0.14 / 0.30 / 0.68 / 1.27 %
 * (the worse port), and the sensor side produced the full requested count up
 * to 100.  At 110 and 120 the sensor side produced half the request or less,
 * with auto exposure and with 2000 us manual exposure alike, so the ceiling
 * is 100.  The ISP reports an 8.044 us 720p line time on that firmware; over
 * the 1080-line window that is about 8.7 ms, close to the 9.09 ms period of
 * 110 fps (an estimate, not measured).  1080p is
 * different and keeps 30: its 26.27 us line time cannot read a frame inside a
 * 60 fps trigger period, so the AP1302 falls back to integer trigger division
 * and gets worse (40 -> 19.9, 60 -> 19.8 fps).  Lifting that needs a vendor
 * firmware whose sensor line time and ISP clock tree are coherent -- patching
 * the blob's HINF_MIPI_FREQ field alone zeroes ISP output because the
 * companion PLL/divider values do not match.  See docs/fps-limit-analysis.md.
 *
 * Raising this ceiling only widens FPS negotiation.  The 640x360 high-fps
 * preview path stays gated on the 640x360 output size, so HD does not inherit
 * it.  The exposure-write safety limit stays 30 fps for every mode. */
#ifndef MAX9296_HD_MAX_FPS
#define MAX9296_HD_MAX_FPS 100U
#endif

/* Hard request ceiling for every mode: the AR0234 rating, 120 fps per
 * sensor.  A request above a mode's max_fps but not above this is only
 * warned about; a higher one is rejected.  On .4 (2026-12-07, #122) a
 * 4-channel 640x360 request of 150 fps programmed MAX_FPS 150, yet each
 * AP1302 output 74.4 fps (about half) while the recorded files were still
 * labeled 150 fps.  The limits behind the former 254 (0x2020 8.8 truncation
 * at 256, the pair health 255000 cap, FSYNC underflow near 1001) all lie
 * above 120. */
#define MAX9296_FPS_HARD_MAX 120U

enum max9296_fps_request_result {
  MAX9296_FPS_REQUEST_REJECT = 0,
  MAX9296_FPS_REQUEST_ALLOW,
  MAX9296_FPS_REQUEST_WARN,
};

static inline enum max9296_fps_request_result
max9296_fps_request_policy(unsigned int fps, unsigned int mode_max_fps) {
  if (!fps || fps > MAX9296_FPS_HARD_MAX || !mode_max_fps)
    return MAX9296_FPS_REQUEST_REJECT;

  if (fps > mode_max_fps)
    return MAX9296_FPS_REQUEST_WARN;

  return MAX9296_FPS_REQUEST_ALLOW;
}

enum max9296_exposure_policy_result {
  MAX9296_EXPOSURE_POLICY_INVALID = 0,
  MAX9296_EXPOSURE_POLICY_ALLOW,
  MAX9296_EXPOSURE_POLICY_WARN,
};

static inline enum max9296_exposure_policy_result
max9296_exposure_policy_decision(unsigned int fps, unsigned int mode_max_fps,
                                 unsigned int qualified_max_fps) {
  if (!fps || !mode_max_fps || !qualified_max_fps ||
      fps > MAX9296_FPS_HARD_MAX)
    return MAX9296_EXPOSURE_POLICY_INVALID;

  if (fps > qualified_max_fps)
    return MAX9296_EXPOSURE_POLICY_WARN;

  return MAX9296_EXPOSURE_POLICY_ALLOW;
}

static inline unsigned int
max9296_exposure_frame_period_us(unsigned int fps) {
  return fps ? 1000000U / fps : 0U;
}

#ifndef MAX9296_360P_SENSOR_MODE
#define MAX9296_360P_SENSOR_MODE MAX9296_360P_SENSOR_MODE_KEEP
#endif

#if MAX9296_360P_SENSOR_MODE != MAX9296_360P_SENSOR_MODE_KEEP && \
    MAX9296_360P_SENSOR_MODE > 15
#error "MAX9296_360P_SENSOR_MODE must be 0..15 or KEEP"
#endif

#define MAX9296_PREVIEW_SENSOR_MODE_CROP_MASK 0x3000U
#define MAX9296_PREVIEW_SENSOR_MODE_INDEX_MASK 0x000fU

#define MAX9296_PREVIEW_ROI_X0 0x0000U
#define MAX9296_PREVIEW_ROI_Y0 0x0000U
#define MAX9296_PREVIEW_ROI_X1 0x4000U
#define MAX9296_PREVIEW_ROI_Y1 0x4000U
#define MAX9296_PREVIEW_ASPECT 0x1000U

static inline unsigned int max9296_preview_sensor_mode(
    unsigned int current_value, unsigned int crop_ctrl,
    unsigned int sensor_mode) {
  return (current_value & ~(MAX9296_PREVIEW_SENSOR_MODE_CROP_MASK |
                            MAX9296_PREVIEW_SENSOR_MODE_INDEX_MASK)) |
         ((crop_ctrl & 0x3U) << 12) |
         (sensor_mode & MAX9296_PREVIEW_SENSOR_MODE_INDEX_MASK);
}

static inline unsigned int max9296_preview_uses_high_fps(unsigned int fps) {
  return fps > 30U && fps <= MAX9296_FPS_HARD_MAX;
}

static inline unsigned int max9296_preview_max_fps_fixed8(unsigned int fps) {
  return fps << 8;
}

static inline unsigned int max9296_mode_max_fps(unsigned int width,
                                                 unsigned int height) {
  if (height == 360U && (width == 640U || width == 1280U))
    return MAX9296_360P_MAX_FPS;

  if (height == 720U && (width == 1280U || width == 2560U))
    return MAX9296_HD_MAX_FPS;

  if (height == 1080U && (width == 1920U || width == 3840U))
    return 30U;

  return 0U;
}

static inline unsigned int
max9296_preview_sensor_mode_override(unsigned int width,
                                     unsigned int height) {
  return width == 640U && height == 360U
             ? MAX9296_360P_SENSOR_MODE
             : MAX9296_360P_SENSOR_MODE_KEEP;
}

static inline unsigned int max9296_preview_output_uses_high_fps(
    unsigned int width, unsigned int height, unsigned int fps) {
  return width == 640U && height == 360U &&
         max9296_preview_uses_high_fps(fps);
}

/*
 * The preview ceiling is one of the registers the driver derives from fps, not
 * the only one: max9296_exposure_fps_seed_capped() carries the other, and the
 * enumeration above max9296_fingerprint_equal() lists the whole set.  This
 * helper models 0x2020 and the 0x6112 write that shares its predicate, so a
 * rate that programs neither returns 0.  Two hardware fingerprints differing
 * only in such a rate agree on this axis and must compare equal on it -- they
 * are the same programmed hardware only if every other axis also agrees.
 *
 * Callers compare this value instead of raw fps, and must not restate the
 * predicate above: the compared value has to follow whatever the writer
 * actually programs, so that changing the window changes both at once.  Note
 * that entering the window, leaving it, and moving inside it all yield
 * different values, because the register encodes the exact rate.
 */
static inline unsigned int max9296_preview_programmed_max_fps(
    unsigned int width, unsigned int height, unsigned int fps) {
  return max9296_preview_output_uses_high_fps(width, height, fps)
             ? max9296_preview_max_fps_fixed8(fps)
             : 0U;
}

#endif
