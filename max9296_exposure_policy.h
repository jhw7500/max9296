#ifndef MAX9296_EXPOSURE_POLICY_H
#define MAX9296_EXPOSURE_POLICY_H

#define MAX9296_EXPOSURE_OVERRIDE_CH0 (1U << 0)
#define MAX9296_EXPOSURE_OVERRIDE_CH1 (1U << 1)

#define MAX9296_EXPOSURE_UPDATE_CH0 MAX9296_EXPOSURE_OVERRIDE_CH0
#define MAX9296_EXPOSURE_UPDATE_CH1 MAX9296_EXPOSURE_OVERRIDE_CH1
#define MAX9296_EXPOSURE_UPDATE_SHARED (1U << 2)

/* Above a mode's exposure_safe_max_fps the replayed seed is capped at this
 * share of the frame period (max9296 #124).  The board kept every frame with
 * exposure at 84% of the period, so 80% leaves a margin below a measured pass. */
#define MAX9296_EXPOSURE_SEED_CAP_PERCENT 80U

enum max9296_exposure_seed_route {
  MAX9296_EXPOSURE_SEED_PAIR = 1,
  MAX9296_EXPOSURE_SEED_CHANNEL,
};

struct max9296_exposure_replay_decision {
  enum max9296_exposure_seed_route route;
  unsigned int value;
  unsigned int requested;
  unsigned int clamped;
  unsigned int has_runtime_override;
};

/* MAX9296_EXPOSURE_SEED_CAP_PERCENT of the frame period in microseconds,
 * rounded to nearest: 6667 at 120 fps, 13333 at 60, 16000 at 50. */
static inline unsigned int max9296_exposure_seed_cap_us(unsigned int fps) {
  return fps ? (MAX9296_EXPOSURE_SEED_CAP_PERCENT * 10000U + fps / 2U) / fps
             : 0U;
}

struct max9296_exposure_control_state {
  unsigned int shared;
  unsigned int ch0;
  unsigned int ch1;
  unsigned int override_mask;
};

static inline struct max9296_exposure_control_state
max9296_exposure_control_update(
    struct max9296_exposure_control_state previous, unsigned int update_mask,
    unsigned int requested_shared, unsigned int requested_ch0,
    unsigned int requested_ch1) {
  struct max9296_exposure_control_state desired = previous;

  if (update_mask & MAX9296_EXPOSURE_UPDATE_SHARED) {
    desired.shared = requested_shared;
    desired.ch0 = requested_shared;
    desired.ch1 = requested_shared;
    desired.override_mask = 0U;
  }

  if (update_mask & MAX9296_EXPOSURE_UPDATE_CH0) {
    desired.ch0 = requested_ch0;
    if (desired.ch0 == desired.shared)
      desired.override_mask &= ~MAX9296_EXPOSURE_OVERRIDE_CH0;
    else
      desired.override_mask |= MAX9296_EXPOSURE_OVERRIDE_CH0;
  }

  if (update_mask & MAX9296_EXPOSURE_UPDATE_CH1) {
    desired.ch1 = requested_ch1;
    if (desired.ch1 == desired.shared)
      desired.override_mask &= ~MAX9296_EXPOSURE_OVERRIDE_CH1;
    else
      desired.override_mask |= MAX9296_EXPOSURE_OVERRIDE_CH1;
  }

  return desired;
}

/* Decide only the cached replay operation. Shared EXP_TIME establishes the
 * normal pair baseline. An explicit EXPOSURE_CHx write changes the contract
 * for the current userspace prepare generation: replay restores each channel
 * exactly, even when that can make a dual-wide pair unusable.
 *
 * The seed is always written, auto or manual exposure alike: on the board the
 * ISP applied the seeded exposure under the product's AE mode too, so skipping
 * it above safe_max_fps left the firmware default in place (max9296 #124).  Above
 * that rate the shared baseline is capped at MAX9296_EXPOSURE_SEED_CAP_PERCENT
 * of the frame period; an explicit EXPOSURE_CHx value is restored as written. */
static inline struct max9296_exposure_replay_decision
max9296_exposure_replay_decision(
    unsigned int dual, unsigned int local_channel,
    unsigned int override_mask, unsigned int fps,
    unsigned int safe_max_fps, unsigned int shared_value,
    unsigned int ch0_value, unsigned int ch1_value) {
  struct max9296_exposure_replay_decision decision;
  unsigned int channel_override =
      local_channel ? MAX9296_EXPOSURE_OVERRIDE_CH1
                    : MAX9296_EXPOSURE_OVERRIDE_CH0;
  unsigned int has_runtime_override =
      dual ? override_mask != 0U : (override_mask & channel_override) != 0U;

  decision.has_runtime_override = has_runtime_override;
  decision.requested = has_runtime_override
                           ? (local_channel ? ch1_value : ch0_value)
                           : shared_value;
  decision.value = decision.requested;
  decision.clamped = 0U;

  if (!has_runtime_override && fps > safe_max_fps) {
    unsigned int cap = max9296_exposure_seed_cap_us(fps);

    if (decision.requested > cap) {
      decision.value = cap;
      decision.clamped = 1U;
    }
  }

  decision.route = dual && !has_runtime_override
                       ? MAX9296_EXPOSURE_SEED_PAIR
                       : MAX9296_EXPOSURE_SEED_CHANNEL;

  return decision;
}

/*
 * The fps footprint of the decision above: whether a cached replay caps the
 * EXP_TIME seed (0x500c) at this rate -- 1 above safe_max_fps, 0 at or below
 * it.  A hardware identity compares this class, not the capped value.  Every
 * STREAMON replays the cache (max9296_s_stream() calls
 * max9296_apply_cached_controls() whether or not prepare reused the epoch), and
 * that replay rewrites 0x500c at the current rate, so a warm reuse cannot leave
 * an earlier rate's seed streaming.  The class keeps the identity at the
 * granularity it had before max9296 #124, when crossing the ceiling decided
 * whether the replay wrote the seed at all; widening warm reuse across the
 * ceiling is a separate decision.  The route itself no longer depends on fps.
 *
 * It asks the real decision rather than restating its condition.  fps is the
 * only axis varied; the others are pinned to an unbounded shared baseline with
 * no runtime override, which is the combination warm reuse would replay under.
 * Changing the condition above therefore changes this value in the same edit --
 * restating a writer's predicate instead of reusing it is exactly what made the
 * preview-ceiling comparison wrong for dual modes.
 */
static inline unsigned int max9296_exposure_fps_seed_capped(
    unsigned int dual, unsigned int fps, unsigned int safe_max_fps) {
  return max9296_exposure_replay_decision(dual, 0U, 0U, fps, safe_max_fps,
                                          ~0U, 0U, 0U)
      .clamped;
}

static inline unsigned int max9296_exposure_channel_is_active(
    unsigned int dual, unsigned int active_local_channel,
    unsigned int requested_local_channel) {
  return dual || active_local_channel == requested_local_channel;
}

static inline unsigned int max9296_exposure_hardware_can_apply(
    unsigned int session_resetting, unsigned int pending_mode_change,
    unsigned int pending_fmt_change, unsigned int topology_matches,
    unsigned int powered, unsigned int firmware_ready,
    unsigned int hardware_valid, unsigned long long initialized_epoch,
    unsigned long long current_epoch) {
  return !session_resetting && !pending_mode_change && !pending_fmt_change &&
         topology_matches && powered && firmware_ready && hardware_valid &&
         initialized_epoch == current_epoch;
}

static inline unsigned int max9296_exposure_override_was_cleared(
    unsigned int previous_mask, unsigned int desired_mask) {
  return (previous_mask & ~desired_mask) != 0U;
}

static inline unsigned int max9296_exposure_session_should_reset(
    unsigned long long current_generation,
    unsigned long long requested_generation) {
  return requested_generation != 0ULL &&
         requested_generation != current_generation;
}

static inline unsigned int max9296_exposure_session_requires_reinit(
    unsigned long long current_generation,
    unsigned long long requested_generation, unsigned int override_mask) {
  return override_mask != 0U &&
         max9296_exposure_session_should_reset(current_generation,
                                               requested_generation);
}

#endif
