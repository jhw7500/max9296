#!/usr/bin/env python3
"""Contract tests for 360p modes, exposure warnings, and AP1302 zoom controls."""

from __future__ import annotations

import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "max9296.c"
POLICY = ROOT / "max9296_360p_policy.h"


def blank_comments(source: str) -> str:
    """Replace every C comment with same-length blanks, preserving offsets.

    Searching this copy keeps a definition search out of prose -- a comment that
    mentions ``name()`` used to let the match span past ``*/`` and swallow the
    next definition -- while offsets still index the original, so callers slice
    real text and a parameter list may legitimately contain ``/`` again.
    """
    return re.sub(
        r"/\*.*?\*/|//[^\n]*",
        lambda match: re.sub(r"[^\n]", " ", match.group(0)),
        source,
        flags=re.S,
    )


def function(source: str, name: str) -> str:
    """Return one C function body using brace matching.

    Raises LookupError when the definition is absent.  No caller treats absence
    as acceptable, and an empty return would satisfy every ``token not in body``
    assertion, so a missing function has to stop the run instead of quietly
    passing the checks that exist to catch its regressions.  The ``if not
    <name>`` guards some callers already carry are kept rather than deleted: they
    are unreachable while this raises, and they are what would keep those
    callers loud if it ever returned a falsy body again.
    """
    searchable = blank_comments(source)
    match = re.search(rf"\b{name}\s*\([^;]*?\)\s*\{{", searchable, re.S)
    if not match:
        raise LookupError(f"C function is missing from the source: {name}")

    start = match.start()
    brace = searchable.find("{", match.start())
    depth = 0
    for index in range(brace, len(searchable)):
        if searchable[index] == "{":
            depth += 1
        elif searchable[index] == "}":
            depth -= 1
            if depth == 0:
                return source[start : index + 1]
    raise LookupError(f"C function body is not brace-matchable: {name}")


def block_at(body: str, marker: str) -> str:
    """Return the brace-matched block whose condition contains marker."""
    index = body.find(marker)
    if index < 0:
        return ""

    brace = body.find("{", index)
    if brace < 0:
        return ""

    depth = 0
    for position in range(brace, len(body)):
        if body[position] == "{":
            depth += 1
        elif body[position] == "}":
            depth -= 1
            if depth == 0:
                return body[brace : position + 1]
    return ""


MAX9296_DZ_MIN = 100
MAX9296_DZ_MAX = 300
SEED_MACROS = {"MAX9296_DZ_DEFAULT": 100, "MAX9296_DZ_CENTER_DEFAULT": 0x8000}


def seed_value_in_range(token: str, low: int, high: int) -> bool:
    """A seed is a known policy macro or a literal inside the ABI range."""
    if token in SEED_MACROS:
        return low <= SEED_MACROS[token] <= high
    try:
        value = int(token, 0)
    except ValueError:
        return False
    return low <= value <= high


def dz_percent_to_fixed8(percent: int) -> int:
    if not 100 <= percent <= 300:
        raise ValueError("digital zoom percent")
    return (percent * 0x100 + 50) // 100


def center_u16_to_fixed8(position: int) -> int:
    if not 0 <= position <= 0xFFFF:
        raise ValueError("normalized center")
    return (position * 0x100 + 0x7FFF) // 0xFFFF


def zoom_restore_slots(dual: bool, enable: int) -> tuple[str, ...]:
    if dual:
        return ("ch0", "ch1")
    return ("ch1",) if enable == 2 else ("ch0",)


def control_write_target(programmed_dual: bool, topology_pending: bool) -> str:
    if topology_pending:
        return "cache-only"
    return "per-channel" if programmed_dual else "global"


def crop_enable_transition(
    cached: bool, requested: bool, streaming: bool
) -> tuple[int, bool, bool, int]:
    """Return errno, cached value, prepare-stale flag, and register writes."""
    if streaming and cached != requested:
        return (-16, cached, False, 0)
    return (0, requested, cached != requested, 0)


def crop_apply_writes(enabled: bool, dual: bool) -> int:
    """Each active AP1302 receives step, X, Y, and factor-last."""
    return (2 if dual else 1) * 4 if enabled else 0


def main() -> int:
    source = SOURCE.read_text(encoding="utf-8")
    policy = POLICY.read_text(encoding="utf-8")
    failures: list[str] = []

    # Public-control conversion contracts. The center ABI stays 0..65535,
    # while AP1302 DZ_CENTER_X/Y use normalized s7.8 (0x0000..0x0100).
    expected_conversions = {
        "dz 100%": (dz_percent_to_fixed8(100), 0x0100),
        "dz 125%": (dz_percent_to_fixed8(125), 0x0140),
        "dz 300%": (dz_percent_to_fixed8(300), 0x0300),
        "center start": (center_u16_to_fixed8(0), 0x0000),
        "center midpoint": (center_u16_to_fixed8(0x8000), 0x0080),
        "center end": (center_u16_to_fixed8(0xFFFF), 0x0100),
    }
    for label, (actual, expected) in expected_conversions.items():
        if actual != expected:
            failures.append(f"{label} conversion: got 0x{actual:x}, expected 0x{expected:x}")

    if zoom_restore_slots(False, 2) != ("ch1",):
        failures.append("single-right zoom must restore the active ch1 cache")
    if control_write_target(False, True) != "cache-only":
        failures.append("pending topology changes must not receive live control I2C")
    if crop_enable_transition(False, True, True) != (-16, False, False, 0):
        failures.append("streaming crop-enable changes must fail without mutation")
    if crop_enable_transition(True, True, True) != (0, True, False, 0):
        failures.append("streaming crop-enable no-op writes must remain idempotent")
    if crop_enable_transition(False, True, False) != (0, True, True, 0):
        failures.append("stopped crop-enable changes must stale prepare without I2C")
    if crop_apply_writes(False, True) != 0:
        failures.append("disabled crop must perform exactly zero AP1302 writes")
    if crop_apply_writes(True, True) != 8:
        failures.append("enabled dual crop must write one full tuple per AP1302")

    # 640x360 is the single-camera tuple; 1280x360 is two 640-wide channels.
    for token in (
        "MAX9296_MODE_1280x360",
        "MAX9296_MODE_640x360",
        "1280,\n        360",
        "640,\n        360",
    ):
        if token not in source:
            failures.append(f"missing 360p mode contract: {token!r}")

    parse_prepare = function(source, "max9296_parse_prepare_command")
    if "command->width == 1280 && command->height == 360" not in parse_prepare:
        failures.append("prepare ABI does not accept the 1280x360 dual tuple")
    if "command->width == 640 && command->height == 360" not in parse_prepare:
        failures.append("prepare ABI does not accept the 640x360 single tuple")

    # max_fps remains the ordinary negotiation limit. Exposure safety is a
    # separate per-mode policy and every direct 0x500c write passes its gate.
    mode_struct = source[source.find("struct max9296_mode_info") :]
    mode_struct = mode_struct[: mode_struct.find("};") + 2]
    if "u32 max_fps;" not in mode_struct:
        failures.append("mode info lost ordinary max_fps")
    if "u32 exposure_safe_max_fps;" not in mode_struct:
        failures.append("mode info lacks separate exposure_safe_max_fps")
    if "#define MAX9296_EXPOSURE_SAFE_MAX_FPS 30" not in source:
        failures.append("conservative 30fps exposure safety policy is missing")
    if '#include "max9296_360p_policy.h"' not in source:
        failures.append("driver does not consume the tested 360p policy")
    if "#define MAX9296_360P_MAX_FPS 120U" not in policy:
        failures.append("default 360p request limit is not the sensor-rated 120fps")
    if "#ifndef MAX9296_360P_MAX_FPS" not in policy:
        failures.append("special builds cannot override the default 360p FPS limit")
    if "#define MAX9296_360P_MAX_FPS" in source:
        failures.append("driver source shadows the tested 360p FPS policy")
    if source.count("MAX9296_360P_MAX_FPS,") < 3:
        failures.append("single, dual, and right-hand 360p modes do not share the policy limit")
    if "invalid fps %u (valid: 1~%u)" not in source:
        failures.append("FPS rejection log still advertises a stale fixed limit")
    if "#define MAX9296_DEFAULT_MAX_FPS 30" not in source:
        failures.append("FHD ordinary max_fps policy is missing")
    if source.count("MAX9296_DEFAULT_MAX_FPS,") < 3:
        failures.append("one or more FHD mode tables no longer cap at 30fps")
    if "#define MAX9296_HD_MAX_FPS 100U" not in policy:
        failures.append("default HD request limit is not the measured 100fps (#133)")
    if "#ifndef MAX9296_HD_MAX_FPS" not in policy:
        failures.append("special builds cannot override the default HD FPS limit")
    if "#define MAX9296_HD_MAX_FPS" in source:
        failures.append("driver source shadows the tested HD FPS policy")
    if source.count("MAX9296_HD_MAX_FPS,") < 4:
        failures.append("init, single, dual, and right-hand HD modes do not share the policy limit")

    enum_interval = function(source, "max9296_enum_frame_interval")
    if "max9296_find_mode(sensor, fie->width, fie->height, false)" not in enum_interval:
        failures.append("frame-interval enumeration does not resolve the requested mode")
    # #122: enumeration advertises every accepted rate.  With the mode-table
    # range a 3840x1080@31 capture negotiated 2560x720 instead and STREAMON
    # failed with -ESTALE on the board.
    if "fie->index >= MAX9296_FPS_HARD_MAX" not in enum_interval:
        failures.append("frame-interval enumeration does not advertise up to the hard FPS limit")
    if "fie->index >= mode->max_fps" in enum_interval:
        failures.append("frame-interval enumeration still stops at the mode table max_fps")

    set_interval = function(source, "max9296_s_frame_interval")
    mode_limit = set_interval.find("max9296_fps_request_policy(")
    fsync_write = set_interval.find("max9296_update_shared_fsync_locked")
    if mode_limit < 0 or fsync_write < 0 or mode_limit > fsync_write:
        failures.append("s_frame_interval does not judge the mode FPS limit before FSYNC")
    elif "-EINVAL" in set_interval[mode_limit:fsync_write] or \
            "goto out" in set_interval[mode_limit:fsync_write]:
        failures.append("s_frame_interval still rejects an FPS above the mode max_fps")
    if "fps > sensor->current_mode->max_fps" in set_interval:
        failures.append("s_frame_interval still compares FPS against the mode max_fps")
    if "fps > MAX9296_FPS_HARD_MAX" not in set_interval:
        failures.append("s_frame_interval lost the hard FPS ceiling")

    set_format_decl = source.find("static int max9296_set_fmt(")
    set_format = (
        function(source[set_format_decl:], "max9296_set_fmt")
        if set_format_decl >= 0
        else ""
    )
    policy_pos = set_format.find("max9296_fps_request_policy(")
    normalize_pos = set_format.find("max9296_normalize_fingerprint_locked(")
    if policy_pos < 0 or normalize_pos < policy_pos:
        failures.append("S_FMT does not judge the new mode against the current FPS")
    elif "-EINVAL" in set_format[policy_pos:normalize_pos] or \
            "goto out" in set_format[policy_pos:normalize_pos]:
        failures.append("S_FMT still rejects a mode below the current FPS")
    if "READ_ONCE(sensor->fps) > new_mode->max_fps" in set_format:
        failures.append("S_FMT still compares the current FPS against the mode max_fps")

    prepare_store = function(source, "sysfs_prepare_store")
    store_policy = prepare_store.find("max9296_fps_request_policy(")
    store_request = prepare_store.find("max9296_prepare_request(")
    if store_policy < 0 or store_request < store_policy or \
            "over mode max" not in prepare_store[store_policy:store_request]:
        failures.append("prepare store does not warn about an FPS above the mode max_fps")

    shared_fsync = function(source, "max9296_configure_shared_fsync_locked")
    power_unlock = shared_fsync.find("mutex_unlock(&max9296_power_lock);")
    peer_warning = shared_fsync.find("over mode ")
    if "max9296_fps_request_policy(" not in shared_fsync or \
            "READ_ONCE(peer->current_mode)" not in shared_fsync:
        failures.append("peer FPS propagation does not judge one snapshot of the peer mode")
    if power_unlock < 0 or peer_warning < power_unlock:
        failures.append("peer over-max warning is not printed after the board power lock is released")

    normalize = function(source, "max9296_normalize_fingerprint_locked")
    if "fps > MAX9296_FPS_HARD_MAX" not in normalize or \
            "fps > mode->max_fps" in normalize:
        failures.append("hardware fingerprints are not bounded by the hard FPS ceiling")
    if "fingerprint->crop_enable = sensor->ctrl_cache.crop_enable;" not in normalize:
        failures.append("runtime fingerprint does not capture crop_enable")

    fingerprint_equal = function(source, "max9296_fingerprint_equal")
    if "left->crop_enable == right->crop_enable" not in fingerprint_equal:
        failures.append("fingerprint equality ignores crop_enable")

    preview_registers = (
        "#define AP1302_REG_ATOMIC 0x1184",
        "#define AP1302_REG_PREVIEW_WIDTH 0x2000",
        "#define AP1302_REG_PREVIEW_HEIGHT 0x2002",
        "#define AP1302_REG_PREVIEW_ROI_X0 0x2004",
        "#define AP1302_REG_PREVIEW_ROI_Y0 0x2006",
        "#define AP1302_REG_PREVIEW_ROI_X1 0x2008",
        "#define AP1302_REG_PREVIEW_ROI_Y1 0x200a",
        "#define AP1302_REG_PREVIEW_ASPECT 0x200c",
        "#define AP1302_REG_PREVIEW_SENSOR_MODE 0x2014",
        "#define AP1302_REG_PREVIEW_LINE_TIME 0x201c",
        "#define AP1302_REG_PREVIEW_MAX_FPS 0x2020",
        "#define AP1302_REG_TRIGGER_MAX_MISMATCH 0x6112",
    )
    for register in preview_registers:
        if register not in source:
            failures.append(f"missing AP1302 preview register contract: {register}")

    context_writer = function(source, "max9296_program_preview_context_channel")
    if not context_writer:
        failures.append("per-AP1302 preview context writer is missing")
    else:
        ordered_tokens = (
            "AP1302_ATOMIC_BEGIN",
            "AP1302_REG_PREVIEW_WIDTH",
            "AP1302_REG_PREVIEW_HEIGHT",
            "AP1302_REG_PREVIEW_ROI_X0",
            "AP1302_REG_PREVIEW_ROI_Y0",
            "AP1302_REG_PREVIEW_ROI_X1",
            "AP1302_REG_PREVIEW_ROI_Y1",
            "AP1302_REG_PREVIEW_ASPECT",
            "AP1302_REG_PREVIEW_SENSOR_MODE",
            "AP1302_REG_PREVIEW_MAX_FPS",
            "AP1302_REG_TRIGGER_MAX_MISMATCH",
            "AP1302_ATOMIC_FINISH",
        )
        positions = [context_writer.find(token) for token in ordered_tokens]
        if any(position < 0 for position in positions) or positions != sorted(positions):
            failures.append("preview context is not programmed in atomic policy order")
        if not re.search(
            r"max9296_preview_sensor_mode\(current_value,\s*2U,\s*sensor_mode\)",
            context_writer,
        ):
            failures.append("PREVIEW_SENSOR_MODE does not preserve unowned bits")
        if "sensor_mode != MAX9296_360P_SENSOR_MODE_KEEP" not in context_writer:
            failures.append("KEEP artifact can still write PREVIEW_SENSOR_MODE")
        if re.search(
            r"maxim_ops_i2c_write\s*\([^;]*AP1302_REG_PREVIEW_LINE_TIME",
            context_writer,
            re.S,
        ):
            failures.append("qualification build must leave PREVIEW_LINE_TIME automatic")

    exposure_write = function(source, "max9296_write_exposure")
    if not exposure_write:
        failures.append("central max9296_write_exposure gate is missing")
    else:
        gate = exposure_write.find("exposure_safe_max_fps")
        write = exposure_write.find("maxim_ops_i2c_write")
        if gate < 0 or write < 0 or gate > write:
            failures.append("exposure FPS policy is not checked before I2C")
    exposure_policy_check = function(source, "max9296_check_exposure_policy")
    for field in (
        "channel",
        "mode",
        "fps",
        "exposure",
        "safe_max_fps",
        "frame_period_us",
        "over_period",
    ):
        if field not in exposure_policy_check:
            failures.append(f"exposure warning path lacks {field}")
    if "max9296_exposure_policy_decision" not in exposure_policy_check:
        failures.append("driver does not consume the tested exposure policy decision")
    if "MAX9296_EXPOSURE_POLICY_WARN" not in exposure_policy_check:
        failures.append("driver lacks the high-FPS warning branch")
    if "-EBUSY" in exposure_policy_check:
        failures.append("mode-valid high-FPS exposure is still rejected with -EBUSY")
    if "warn_high_fps" not in exposure_policy_check:
        failures.append("exposure preflight cannot suppress duplicate high-FPS warnings")

    # max9296 #82. Whether a request reaches the frame period is a property of
    # the requested rate, not of the qualified-range boundary, so the comparison
    # must not live only inside that warning: every mode at or below
    # safe_max_fps used to report nothing. Remove the qualified-range block and
    # require the remainder to still compare the frame period.
    qualified_block = block_at(
        exposure_policy_check, "MAX9296_EXPOSURE_POLICY_WARN && warn_high_fps"
    )
    if not qualified_block:
        failures.append("qualified-range warning block is not brace-matchable")
    elif "frame_period_us" not in exposure_policy_check.replace(qualified_block, "", 1):
        failures.append(
            "frame period is compared only inside the qualified-range warning"
        )

    # max9296 #82. The hardware identity must follow what fps actually programs
    # rather than the requested rate, so it derives the preview ceiling from the
    # same predicate the writer uses instead of reading fps directly.
    fingerprint_equal = function(source, "max9296_fingerprint_equal")
    if not fingerprint_equal:
        failures.append("max9296_fingerprint_equal is missing")
    else:
        if "max9296_fingerprint_preview_max_fps" not in fingerprint_equal:
            failures.append(
                "hardware identity does not derive the programmed preview ceiling"
            )
        if "max9296_fingerprint_exposure_seed_capped" not in fingerprint_equal:
            failures.append(
                "hardware identity does not compare the exposure seed cap class"
            )
        if "->fps==" in re.sub(r"\s+", "", fingerprint_equal):
            failures.append("hardware identity still compares raw fps")

    # The preview ceiling is not the only register derived from fps: above the
    # mode's exposure ceiling the cached replay caps the EXP_TIME seed at a
    # share of the frame period (max9296 #124). Prepare's warm reuse skips that
    # replay, and on the 720p modes crossing the ceiling is invisible to the
    # preview ceiling, so the identity carries whether the cap applies as its
    # own term -- derived by asking the real decision rather than by restating
    # its condition. The capped value itself is rewritten by every STREAMON
    # replay, so the identity does not compare it.
    seed_derivation = function(
        source, "max9296_fingerprint_exposure_seed_capped"
    )
    if not seed_derivation:
        failures.append("exposure seed cap derivation is missing")
    else:
        if "max9296_exposure_fps_seed_capped" not in seed_derivation:
            failures.append(
                "seed cap derivation does not ask the real replay decision"
            )
        if "exposure_safe_max_fps" not in seed_derivation:
            failures.append(
                "seed cap derivation does not use the mode's exposure ceiling"
            )
        if ">" in re.sub(r"\s+", "", seed_derivation).replace("->", ""):
            failures.append("seed cap derivation restates the fps comparison")

    # max9296 #82 round-1 blocker. The register writer halves the width for dual
    # modes before it evaluates the preview predicate, so the identity
    # comparison must apply that same transformation instead of the raw stored
    # width, which derives 0 at every dual rate.
    preview_derivation = function(source, "max9296_fingerprint_preview_max_fps")
    if not preview_derivation:
        failures.append("per-channel preview ceiling derivation is missing")
    elif "max9296_mode_is_dual" not in preview_derivation:
        failures.append("preview ceiling derivation ignores the dual-mode width")

    # Request identity keeps raw fps: a prepare resubmission or a match= report
    # that differs only in cadence is a different command.
    request_equal = function(source, "max9296_request_fingerprint_equal")
    if not request_equal:
        failures.append("request identity predicate is missing")
    elif "->fps==" not in re.sub(r"\s+", "", request_equal):
        failures.append("request identity does not compare raw fps")

    # Both request-identity consumers must keep seeing the cadence: the
    # generation-rebind guard and the sysfs match= bit.
    prepare_request = function(source, "max9296_prepare_request")
    if not prepare_request:
        failures.append("max9296_prepare_request is missing")
    elif "prepare_fingerprint.fps!=" not in re.sub(r"\s+", "", prepare_request):
        failures.append("generation rebind guard does not compare raw fps")
    prepare_show = function(source, "sysfs_prepare_show")
    if not prepare_show:
        failures.append("sysfs_prepare_show is missing")
    elif "max9296_request_fingerprint_equal" not in prepare_show:
        failures.append("sysfs match= does not use request identity")

    # The independent frame-period warning must be bounded and must not fire at
    # the AP1302 AE ceiling firmware default, which equals the 30 fps period
    # exactly. Scope this to that block: the qualified-range warning above keeps
    # reporting over_period with >= as a field, which is not a gate.
    independent_block = block_at(
        exposure_policy_check,
        "warn_high_fps && decision != MAX9296_EXPOSURE_POLICY_WARN",
    )
    if not independent_block:
        failures.append("independent frame-period block is not brace-matchable")
    else:
        if "printk_ratelimited" not in independent_block:
            failures.append("frame-period warning is not ratelimited")
        if "exposure>=frame_period_us" in re.sub(r"\s+", "", independent_block):
            failures.append(
                "frame-period gate still warns at the AE ceiling default"
            )

    direct_exposure_writes = re.findall(
        r"maxim_ops_i2c_write\s*\([^;]*?AP1302_REG_EXP_TIME", source, re.S
    )
    if len(direct_exposure_writes) != 1:
        failures.append(
            "all AP1302 0x500c writes must funnel through one guarded helper "
            f"(found {len(direct_exposure_writes)})"
        )

    apply_channel_controls = function(source, "max9296_apply_channel_controls")

    # Exposure lifetime contract (max9296 #67). The pure policy is compiled by
    # max9296_exposure_policy_test.c, while the production state adapter is
    # compiled over exhaustive states by max9296_exposure_replay_binding_test.py.
    # Keep only structural wiring checks here.
    if '#include "max9296_exposure_policy.h"' not in source:
        failures.append("driver does not consume the tested exposure replay policy")
    if "struct v4l2_ctrl *exposure_cluster[3];" not in source:
        failures.append("shared and per-channel exposure controls are not clustered")
    if "v4l2_ctrl_cluster(ARRAY_SIZE(ctrls->exposure_cluster)," not in source:
        failures.append("exposure control cluster is not registered")
    for member in ("exposure_ch0", "exposure_ch1"):
        if (
            f"ctrls->{member}->flags |= V4L2_CTRL_FLAG_EXECUTE_ON_WRITE;"
            not in source
        ):
            failures.append(
                f"cluster member {member} cannot publish callback-adjusted G_CTRL values"
            )
    init_controls = function(source, "max9296_init_controls")
    exp_cfg_start = init_controls.find("cfg_exp_time")
    exp_cfg_end = init_controls.find("ctrls->exp_time =", exp_cfg_start)
    exp_cfg = init_controls[exp_cfg_start:exp_cfg_end]
    if exp_cfg_start < 0 or exp_cfg_end < 0 or (
        "V4L2_CTRL_FLAG_EXECUTE_ON_WRITE" not in exp_cfg
    ):
        failures.append("same-value shared exposure cannot reset runtime overrides")
    if "exposure_override_mask" not in source:
        failures.append("driver does not track explicit per-channel exposure overrides")
    if "bool exposure_reinit_required;" not in source:
        failures.append("driver does not persist unresolved exposure hardware state")
    exposure_cluster_set = function(source, "max9296_set_exposure_cluster")
    if "max9296_exposure_control_update(" not in exposure_cluster_set:
        failures.append("V4L2 exposure cluster does not consume the tested state policy")
    for token in (
        "max9296_exposure_channel_is_active(",
        "max9296_exposure_override_was_cleared(",
        "max9296_require_exposure_reinit_locked(sensor);",
    ):
        if token not in exposure_cluster_set:
            failures.append(f"live exposure cluster misses session policy: {token}")
    if not re.search(
        r"write_ch0_hardware\s*=\s*write_ch0\s*&&\s*"
        r"max9296_exposure_channel_is_active\([^;]+0U\)",
        exposure_cluster_set,
        re.S,
    ) or not re.search(
        r"write_ch1_hardware\s*=\s*write_ch1\s*&&\s*"
        r"max9296_exposure_channel_is_active\([^;]+1U\)",
        exposure_cluster_set,
        re.S,
    ):
        failures.append("inactive single-channel exposure can still hit global 0x3c")
    if not re.search(
        r"active_local_channel\s*=\s*"
        r"sensor->initialized_fingerprint\.enable\s*==\s*0x02\s*\?\s*1U\s*:\s*0U",
        exposure_cluster_set,
        re.S,
    ):
        failures.append("single exposure uses requested enable instead of live topology")
    apply_hardware_pos = exposure_cluster_set.find("apply_hardware =")
    apply_hardware_end = exposure_cluster_set.find(";", apply_hardware_pos)
    apply_hardware_expr = exposure_cluster_set[
        apply_hardware_pos:apply_hardware_end
    ]
    if (
        apply_hardware_pos < 0
        or apply_hardware_end < 0
        or "max9296_exposure_hardware_can_apply(" not in apply_hardware_expr
    ):
        failures.append("live exposure I2C does not use the tested hardware-state gate")
    for token in (
        "sensor->enable == sensor->initialized_fingerprint.enable",
        "READ_ONCE(sensor->hardware_valid)",
        "READ_ONCE(sensor->initialized_epoch)",
        "READ_ONCE(max9296_hw_epoch)",
    ):
        if token not in apply_hardware_expr:
            failures.append(f"live exposure hardware-state gate is incomplete: {token}")
    invalidate_exposure = function(
        source, "max9296_invalidate_exposure_hardware_locked"
    )
    for token in (
        "max9296_require_exposure_reinit_locked(sensor);",
        "sensor->ctrl_cache.firmware_ready = false;",
    ):
        if token not in invalidate_exposure:
            failures.append(
                f"exposure lifetime change does not invalidate hardware: {token}"
            )
    power_lock = invalidate_exposure.find("mutex_lock(&max9296_power_lock);")
    hardware_clear = invalidate_exposure.find(
        "WRITE_ONCE(sensor->hardware_valid, false);"
    )
    epoch_clear = invalidate_exposure.find(
        "WRITE_ONCE(sensor->initialized_epoch, 0);"
    )
    stream_clear = invalidate_exposure.find(
        "WRITE_ONCE(sensor->stream_commit_epoch, 0);"
    )
    power_unlock = invalidate_exposure.find("mutex_unlock(&max9296_power_lock);")
    if not (
        0 <= power_lock < hardware_clear < epoch_clear < stream_clear < power_unlock
    ):
        failures.append("exposure invalidation bypasses the final power/FSYNC authority lock")
    require_reinit = function(source, "max9296_require_exposure_reinit_locked")
    for token in (
        "sensor->ctrl_cache.exposure_reinit_required = true;",
        "max9296_mark_prepare_stale_locked(sensor);",
    ):
        if token not in require_reinit:
            failures.append(f"exposure reinit state is not durable: {token}")
    override_commit = exposure_cluster_set.find(
        "sensor->ctrl_cache.exposure_override_mask = desired.override_mask;"
    )
    stale_runtime_session = exposure_cluster_set.find(
        "max9296_mark_prepare_stale_locked(sensor);"
    )
    if (
        override_commit < 0
        or stale_runtime_session < override_commit
        or "if (desired.override_mask)"
        not in exposure_cluster_set[override_commit:stale_runtime_session]
    ):
        failures.append(
            "runtime exposure override does not block cross-process warm reuse"
        )
    if re.search(
        r"ctrl_cache\.exposure\s*\?\s*sensor->ctrl_cache\.exposure\s*:\s*10000",
        apply_channel_controls,
    ):
        failures.append("explicit shared exposure zero is replaced during replay")
    cached_exposure = function(source, "max9296_cached_exposure_value")
    if "return sensor->ctrl_cache.exposure;" not in cached_exposure or (
        "return 10000;" in cached_exposure
    ):
        failures.append("non-overridden channels do not replay the exact shared baseline")

    set_ctrl = function(source, "max9296_s_ctrl")
    for channel in ("ch0", "ch1"):
        cached_value_calls = re.findall(
            rf"max9296_cached_exposure_value\(\s*sensor,\s*"
            rf"&sensor->ctrl_cache\.{channel}\s*\)",
            set_ctrl,
        )
        if len(cached_value_calls) < 2:
            failures.append(
                f"manual AE transition loses an explicit zero override on {channel}"
            )

    exposure_cases = (
        "V4L2_CID_EXP_TIME",
        "V4L2_CID_EXPOSURE_CH0",
        "V4L2_CID_EXPOSURE_CH1",
    )
    cluster_return = set_ctrl.find("return max9296_set_exposure_cluster(sensor);")
    for cid in exposure_cases:
        if re.search(rf"case\s+{cid}\s*:", set_ctrl[cluster_return:]):
            failures.append(f"{cid} still has a split path outside its V4L2 cluster")
    cache_ctrl = function(source, "max9296_cache_ctrl")
    for cid in exposure_cases:
        if re.search(rf"case\s+{cid}\s*:", cache_ctrl):
            failures.append(f"dead cache path can bypass clustered state for {cid}")

    prepare_request = function(source, "max9296_prepare_request")
    for token in (
        "max9296_exposure_session_should_reset",
        "max9296_exposure_session_requires_reinit",
        "__v4l2_ctrl_s_ctrl(sensor->ctrls.exp_time",
    ):
        if token not in prepare_request:
            failures.append(f"prepare generation does not reset exposure session: {token}")
    fingerprint_guard = prepare_request.find(
        "!max9296_prepare_matches_locked(sensor, fingerprint)"
    )
    session_reinit = prepare_request.find("max9296_exposure_session_requires_reinit(")
    session_reset = prepare_request.find("max9296_exposure_session_should_reset(")
    dirty_gate = prepare_request.find(
        "if (sensor->ctrl_cache.exposure_reinit_required)", session_reset
    )
    invalidate_hardware = prepare_request.find(
        "max9296_invalidate_exposure_hardware_locked(sensor);", dirty_gate
    )
    clear_hardware_current = prepare_request.find(
        "hardware_current = false;", dirty_gate
    )
    if not (
        0
        <= fingerprint_guard
        < session_reinit
        < session_reset
        < dirty_gate
        < invalidate_hardware
        < clear_hardware_current
    ):
        failures.append(
            "new generation can retain overridden hardware without the exposure reinit gate"
        )
    if not re.search(
        r"static\s+int\s+max9296_apply_channel_controls\s*\(", source
    ):
        failures.append("channel control replay does not return I2C failures")
    if "return first_err;" in apply_channel_controls or not re.search(
        r"return\s+exposure_err;\s*\}$", apply_channel_controls
    ):
        failures.append(
            "cached replay does not fail when an explicit exposure override is unknown"
        )
    if not re.search(
        r"exposure_must_succeed\s*=\s*"
        r"exposure_decision\.has_runtime_override\s*\|\|\s*"
        r"sensor->ctrl_cache\.exposure_reinit_required",
        apply_channel_controls,
        re.S,
    ) or "if (ret && exposure_must_succeed)" not in apply_channel_controls:
        failures.append("reconciliation can clear sticky state after a failed exposure write")
    if apply_channel_controls.count("ret = max9295_mfp4_set") < 2:
        failures.append("cached MCP4018 gate failures are not observed for diagnostics")
    if "if (ret && !first_err)" not in apply_channel_controls:
        failures.append("best-effort cached-control replay no longer records I2C errors")

    cached_controls = function(source, "max9296_apply_cached_controls")
    if not re.search(r"static\s+int\s+max9296_apply_cached_controls\s*\(", source):
        failures.append("cached control replay cannot report failure")
    ready_pos = cached_controls.find("sensor->ctrl_cache.firmware_ready = true;")
    return_pos = cached_controls.find("return first_err;")
    if ready_pos < 0 or return_pos < ready_pos:
        failures.append("cached controls publish firmware_ready despite failure")

    preflight_prepare = function(source, "max9296_preflight_prepare_locked")
    for token in (
        "fingerprint->mode",
        "fingerprint->fps > MAX9296_FPS_HARD_MAX",
        "fingerprint->crop_enable",
        "sensor->ctrl_cache.dz",
        "sensor->ctrl_cache.ch0.dz_x",
        "sensor->ctrl_cache.ch0.dz_y",
        "sensor->ctrl_cache.ch1.dz_x",
        "sensor->ctrl_cache.ch1.dz_y",
        "max9296_check_exposure_policy",
    ):
        if token not in preflight_prepare:
            failures.append(f"complete prepare preflight is missing: {token}")

    prepare_hardware = function(source, "max9296_prepare_hardware_locked")
    replay_success = prepare_hardware.find("max9296_apply_cached_controls(sensor)")
    clear_dirty = prepare_hardware.find(
        "sensor->ctrl_cache.exposure_reinit_required = false;", replay_success
    )
    publish_hardware = prepare_hardware.find("sensor->hardware_valid = true;")
    if not (0 <= replay_success < clear_dirty < publish_hardware):
        failures.append("firmware init publishes hardware before clearing exposure recovery")
    prepare_order = (
        "max9296_preflight_prepare_locked",
        "max9296_set_mode",
        "max9296_loadfw",
        "max9296_post_firmware_program_locked",
        "max9296_apply_cached_crop",
        "max9296_apply_cached_controls",
        "sensor->initialized_fingerprint = *fingerprint",
        "sensor->hardware_valid = true",
    )
    positions = [prepare_hardware.find(token) for token in prepare_order]
    if any(position < 0 for position in positions) or positions != sorted(positions):
        failures.append("prepare does not publish hardware in truthful replay order")

    stream_on = function(source, "max9296_s_stream")
    stream_fingerprint_guard = stream_on.find(
        "!max9296_prepare_matches_locked(sensor, &fingerprint)"
    )
    stream_dirty_gate = stream_on.find(
        "sensor->ctrl_cache.exposure_reinit_required", stream_fingerprint_guard
    )
    stream_invalidate = stream_on.find(
        "max9296_invalidate_exposure_hardware_locked(sensor);", stream_dirty_gate
    )
    stream_reinit = stream_on.find(
        "max9296_prepare_hardware_locked(sensor, &fingerprint)", stream_invalidate
    )
    if not (
        0
        <= stream_fingerprint_guard
        < stream_dirty_gate
        < stream_invalidate
        < stream_reinit
    ):
        failures.append("legacy STREAMON can warm-reuse unresolved exposure hardware")

    # Bench-verified AP1302 register meanings. 0x1012 is only the immediate
    # transition selector; 0x1014 is optical zoom and must not be an X/Y target.
    register_contracts = (
        "#define AP1302_REG_DZ_TGT_FCT 0x1010",
        "#define AP1302_REG_DZ_STEP_FCT 0x1012",
        "#define AP1302_REG_DZ_CENTER_X 0x118c",
        "#define AP1302_REG_DZ_CENTER_Y 0x118e",
        "#define AP1302_DZ_STEP_IMMEDIATE 0x8000",
        "#define MAX9296_DZ_DEFAULT 100",
        "#define MAX9296_DZ_CENTER_DEFAULT 0x8000",
    )
    for contract in register_contracts:
        if contract not in source:
            failures.append(f"missing zoom register contract: {contract}")

    for cid in (
        "V4L2_CID_DZ",
        "V4L2_CID_DZ_X",
        "V4L2_CID_DZ_Y",
        "V4L2_CID_DZ_X_CH0",
        "V4L2_CID_DZ_X_CH1",
        "V4L2_CID_DZ_Y_CH0",
        "V4L2_CID_DZ_Y_CH1",
    ):
        if f"#define {cid} " not in source:
            failures.append(f"missing V4L2 zoom control: {cid}")

    # A dual MAX9296 stream concatenates both AP1302 outputs and therefore
    # requires one common zoom factor. Per-channel factor controls would allow
    # different sensor readout heights and corrupt the combined frame.
    for unsafe_cid in ("V4L2_CID_DZ_CH0", "V4L2_CID_DZ_CH1"):
        if f"#define {unsafe_cid} " in source:
            failures.append(f"unsafe per-channel zoom factor remains: {unsafe_cid}")

    if (
        "#define V4L2_CID_CROP_ENABLE "
        "(V4L2_CID_USER_BASE + 0x102b)" not in source
    ):
        failures.append("missing public crop_enable control ID")

    control_state = source[source.find("struct max9296_ctrls") :]
    control_state = control_state[: control_state.find("};") + 2]
    for field in (
        "struct v4l2_ctrl *crop_enable;",
        "struct v4l2_ctrl *crop_cluster[5];",
    ):
        if field not in control_state:
            failures.append(f"crop V4L2 state has no persistent field: {field}")

    fingerprint_state = source[source.find("struct max9296_hw_fingerprint") :]
    fingerprint_state = fingerprint_state[: fingerprint_state.find("};") + 2]
    if "bool crop_enable;" not in fingerprint_state:
        failures.append("hardware fingerprint omits crop_enable")

    channel_cache = source[source.find("struct max9296_channel_ctrl") :]
    channel_cache = channel_cache[: channel_cache.find("};") + 2]
    for field in ("int dz_x;", "int dz_y;"):
        if field not in channel_cache:
            failures.append(f"zoom state is not restart-persistent: {field}")
    if "int dz;" in channel_cache:
        failures.append("zoom factor must be common, not cached per channel")

    shared_cache = source[source.find("struct max9296_ctrl_cache") :]
    shared_cache = shared_cache[: shared_cache.find("};") + 2]
    if "int dz;" not in shared_cache:
        failures.append("common zoom factor is not restart-persistent")
    if "bool crop_enable;" not in shared_cache:
        failures.append("crop enable is not restart-persistent")

    init_controls_decl = source.find("static int max9296_init_controls(")
    init_controls = (
        function(source[init_controls_decl:], "max9296_init_controls")
        if init_controls_decl >= 0
        else ""
    )
    crop_config = re.search(
        r"\.id\s*=\s*V4L2_CID_CROP_ENABLE.*?"
        r"\.type\s*=\s*V4L2_CTRL_TYPE_BOOLEAN.*?\.def\s*=\s*0",
        init_controls,
        re.S,
    )
    if not crop_config:
        failures.append("crop_enable is not a default-false boolean control")
    cluster_tokens = (
        "ctrls->crop_cluster[0] = ctrls->dz;",
        "ctrls->crop_cluster[1] = ctrls->dz_x_ch0;",
        "ctrls->crop_cluster[2] = ctrls->dz_y_ch0;",
        "ctrls->crop_cluster[3] = ctrls->dz_x_ch1;",
        "ctrls->crop_cluster[4] = ctrls->dz_y_ch1;",
        "v4l2_ctrl_cluster(ARRAY_SIZE(ctrls->crop_cluster), ctrls->crop_cluster)",
    )
    for token in cluster_tokens:
        if token not in init_controls:
            failures.append(f"persistent crop tuple cluster is incomplete: {token}")

    post_firmware = function(source, "max9296_post_firmware_program_locked")
    if "max9296_apply_cached_crop" in post_firmware:
        failures.append("preview-context helper still owns crop replay ordering")

    stream_on = function(source, "max9296_s_stream")
    crop_call = re.search(
        r"ret\s*=\s*max9296_apply_cached_crop\s*\([^;]*?\)\s*;", stream_on, re.S
    )
    crop_replay = crop_call.start() if crop_call else -1
    stream_commit = stream_on.find("max9296_stream_commit_locked(sensor)")
    if crop_replay < 0 or stream_commit < 0 or crop_replay > stream_commit:
        failures.append(
            "controls cached after prepare are not replayed before output commit"
        )
    # The abort releases the FSYNC reservation through the guarded helper, not
    # the bare one: sensor->streaming is written only after this replay succeeds,
    # so a repeat STREAMON that fails here belongs to an instance the kthread is
    # still pulsing for, and taking its reservation away would let a stopped peer
    # move the cadence under it.
    # Anchor on the crop call's OWN result check. Searching forward for any
    # `if (ret)` lets the anchor slide onto the sibling controls exit when the
    # crop abort is deleted outright, and that exit's untouched guarded call then
    # satisfies the check while max9296_apply_cached_crop()'s result is never
    # tested at all.
    else:
        after = stream_on[crop_call.end():]
        abort = re.match(r"\s*if\s*\(\s*ret\s*(?:<\s*0\s*)?\)\s*\{?", after)
        exit_at = after.find("goto out;") if abort else -1
        if not abort or exit_at < 0 or (
            "max9296_drop_fsync_contract_if_idle_locked(sensor)"
            not in after[abort.end():exit_at]
        ):
            failures.append("pre-output crop failure does not abort STREAMON cleanly")

    enable_decl = source.find("static int max9296_enable(void *data)")
    enable_worker = (
        function(source[enable_decl:], "max9296_enable") if enable_decl >= 0 else ""
    )
    latest_crop = enable_worker.find("crop_ret = max9296_apply_cached_crop(sensor)")
    output_enable = enable_worker.find("max9296_enable_output_locked(sensor)")
    if latest_crop < 0 or output_enable < 0 or latest_crop > output_enable:
        failures.append(
            "enable worker does not replay the latest crop before CSI output"
        )
    elif "if (crop_ret)" not in enable_worker[latest_crop:output_enable] or (
        "else if" not in enable_worker[latest_crop:output_enable]
    ):
        failures.append("enable worker can consume output request after crop failure")

    apply_crop = function(source, "max9296_apply_cached_crop")
    branch = apply_crop.find("if (enabled) {")
    first_write = apply_crop.find("max9296_write_zoom_channel")
    if branch < 0 or first_write < 0 or branch > first_write:
        failures.append("crop apply does not resolve the tuple before every AP1302 write")
    # Disabling crop must restore the per-mode seed, not skip the write. Skipping
    # let a runtime dz/dz_x/dz_y outlive crop_enable=0, a gstApp restart and a
    # board hard reset (measured 2026-09-21).
    if first_write >= 0 and "return 0;" in apply_crop[:first_write]:
        failures.append("disabled crop still skips the AP1302 write instead of seeding defaults")
    for token in (
        "max9296_zoom_seed_from_mode(sensor, mode, &seed)",
        "max9296_zoom_seed_factor(sensor, mode)",
    ):
        if token not in apply_crop:
            failures.append(f"disabled crop does not seed the per-mode default: {token}")
    if "sensor->enable == 0x02" not in apply_crop:
        failures.append("single-right firmware reload does not select the active ch1 crop cache")
    if "max9296_hw_is_dual(sensor)" not in apply_crop:
        failures.append("crop restore does not use the programmed hardware topology")
    if apply_crop.count(", dz);") < 3:
        failures.append("single and both dual AP1302 writes do not share one resolved zoom factor")
    # The right-hand single-channel tables share their public mode ids with the
    # left-hand ones and are normalised away before current_mode is published,
    # so seeding from current_mode would silently apply the left-hand values on
    # a single-right topology and make the _R entries' seeds unreachable.
    if "max9296_zoom_seed_mode_locked(sensor)" not in apply_crop:
        failures.append("crop seed does not resolve the exact table being programmed")
    if "sensor->current_mode" in apply_crop:
        failures.append("crop seed still reads current_mode, which cannot name an _R table")
    # sensor->enable is the requested value and sysfs can move it without
    # reprogramming, so a published hardware identity must win over the
    # prepare resolver. Otherwise the wrong-seed class returns via the other
    # input the resolver reads.
    seed_mode = function(source, "max9296_zoom_seed_mode_locked")
    for token in (
        "READ_ONCE(sensor->hardware_valid)",
        "sensor->initialized_fingerprint.mode",
        "max9296_resolve_prepare_mode_locked(sensor)",
    ):
        if token not in seed_mode:
            failures.append(f"seed source does not prefer the programmed identity: {token}")
    # The seed bypasses max9296_preflight_prepare_locked, which is what
    # range-checks the user tuple, so it needs its own validation.
    seed_factor = function(source, "max9296_zoom_seed_factor")
    if "MAX9296_DZ_MIN" not in seed_factor or "MAX9296_DZ_MAX" not in seed_factor:
        failures.append("mode seed zoom factor is not range-checked")
    if "return MAX9296_DZ_DEFAULT;" not in seed_factor:
        failures.append("out-of-range seed factor does not fall back to the default")
    seed_center = function(source, "max9296_zoom_seed_center")
    if "65535" not in seed_center or "MAX9296_DZ_CENTER_DEFAULT" not in seed_center:
        failures.append("mode seed centre is not range-checked")

    # The disabled seed is declared per resolution so a future mode can diverge
    # the way the vendor 720p tables did (1.25x in c555c59).
    mode_struct = source[source.find("struct max9296_mode_info {") :]
    mode_struct = mode_struct[: mode_struct.find("};") + 2]
    for field in ("u32 default_dz;", "u32 default_dz_x;", "u32 default_dz_y;"):
        if field not in mode_struct:
            failures.append(f"mode table cannot carry a per-resolution zoom seed: {field}")
    table_start = source.find("static const struct max9296_mode_info max9296_mode_init_data")
    table_end = source.find("static bool max9296_mode_is_dual(")
    if table_start < 0 or table_end < 0:
        failures.append("mode tables not found")
    else:
        table = source[table_start:table_end]
        # Parse each entry instead of counting tokens. A future mode must be
        # able to diverge its own seed -- the c555c59 720p case the struct
        # comment names -- while an entry with a missing or out-of-range seed
        # still fails. Counting MAX9296_DZ_DEFAULT occurrences forbade exactly
        # the divergence the fields exist to allow.
        entries = re.findall(
            r"MAX9296_EXPOSURE_SAFE_MAX_FPS,\s*([^}]*?)\}", table, re.S
        )
        if not entries:
            failures.append("mode table entries could not be parsed")
        for index, tail in enumerate(entries):
            seed = [token.strip() for token in tail.split(",") if token.strip()]
            if len(seed) != 3:
                failures.append(
                    f"mode entry {index} does not declare exactly three seed values"
                )
                continue
            factor, center_x, center_y = seed
            if not seed_value_in_range(factor, MAX9296_DZ_MIN, MAX9296_DZ_MAX):
                failures.append(f"mode entry {index} zoom factor seed is out of range")
            for axis, value in (("x", center_x), ("y", center_y)):
                if not seed_value_in_range(value, 0, 65535):
                    failures.append(
                        f"mode entry {index} zoom centre {axis} seed is out of range"
                    )

    apply_start = source.find("static int max9296_apply_cached_crop(")
    apply_end = apply_start + len(apply_crop) if apply_start >= 0 else -1
    call_sites = [
        match.start()
        for match in re.finditer(r"max9296_write_zoom_channel\s*\(", source)
    ]
    if not call_sites or any(
        not (apply_start <= site < apply_end) for site in call_sites[1:]
    ):
        failures.append("crop register writer is reachable outside the enable gate")

    write_zoom = function(source, "max9296_write_zoom_channel")
    if "u32 dz_percent" not in write_zoom:
        failures.append("zoom writer does not receive the common factor explicitly")
    if "max9296_dz_percent_to_fixed8(dz_percent)" not in write_zoom:
        failures.append("zoom writer still derives the factor from per-channel state")

    set_ctrl = function(source, "max9296_s_ctrl")
    enable_case = set_ctrl.find("ctrl->id == V4L2_CID_CROP_ENABLE")
    cache_pos = set_ctrl.find("max9296_cache_ctrl(sensor, ctrl)")
    if enable_case < 0 or cache_pos < 0 or enable_case > cache_pos:
        failures.append("crop_enable is cached before its streaming admission check")
    enable_end = set_ctrl.find("return 0;", enable_case)
    enable_block = set_ctrl[enable_case:enable_end] if enable_end >= 0 else ""
    for token in (
        "sensor->streaming",
        "return -EBUSY;",
        "sensor->ctrl_cache.crop_enable = requested;",
        "max9296_mark_prepare_stale_locked(sensor);",
    ):
        if token not in enable_block:
            failures.append(f"crop_enable transition contract missing: {token}")
    if "max9296_apply_cached_crop" in enable_block:
        failures.append("crop_enable transition performs forbidden live I2C")
    if "sensor->streaming && sensor->ctrl_cache.crop_enable != requested" not in enable_block:
        failures.append("crop_enable rejects a streaming no-op as if it were a transition")

    cluster_cache = set_ctrl.find("ctrl == sensor->ctrls.dz")
    cluster_apply = set_ctrl.find("max9296_apply_cached_crop(sensor)", cluster_cache)
    if cluster_cache < 0 or cluster_apply < cluster_cache:
        failures.append("clustered crop tuple is not applied atomically")
    for member in (
        "sensor->ctrls.dz->is_new",
        "sensor->ctrls.dz_x_ch0->is_new",
        "sensor->ctrls.dz_y_ch0->is_new",
        "sensor->ctrls.dz_x_ch1->is_new",
        "sensor->ctrls.dz_y_ch1->is_new",
    ):
        if member not in set_ctrl:
            failures.append(f"cluster callback ignores requested member: {member}")

    pending_pos = set_ctrl.find("sensor->pending_mode_change")
    if cache_pos < 0 or pending_pos < cache_pos:
        failures.append("pending topology controls are not cached before live-I2C suppression")
    if "sensor->pending_fmt_change" not in set_ctrl or "return 0;" not in set_ctrl[pending_pos:]:
        failures.append("pending format/topology changes do not suppress live control I2C")
    if "max9296_hw_is_dual(sensor)" not in set_ctrl:
        failures.append("live control addressing does not use programmed hardware topology")
    exposure_preflight = set_ctrl.find("max9296_preflight_exposure")
    if exposure_preflight < 0 or exposure_preflight > cache_pos:
        failures.append("direct exposure is cached before safety preflight")
    if "power_count > 0 && sensor->ctrl_cache.firmware_ready" in set_ctrl:
        failures.append("powered-off exposure requests bypass the safety policy")

    stream_commit = function(source, "max9296_stream_commit_locked")
    for flag in ("pending_mode_change", "pending_fmt_change"):
        clear = f"sensor->{flag} = false;"
        if clear not in stream_commit:
            failures.append(
                f"legacy S_FMT -> STREAMON does not clear {flag} before live controls"
            )

    prepare_store = function(source, "sysfs_prepare_store")
    if "fingerprint.crop_enable = READ_ONCE(sensor->ctrl_cache.crop_enable);" not in prepare_store:
        failures.append("prepare request does not snapshot crop_enable")
    prepare_show = function(source, "sysfs_prepare_show")
    if "crop_enable=%u" not in prepare_show or "prepared.crop_enable" not in prepare_show:
        failures.append("prepare status does not report requested crop_enable")

    for admission_name in (
        "max9296_prepare_request_locked",
        "max9296_prepare_request",
        "max9296_s_stream",
    ):
        admission = function(source, admission_name)
        preflight = admission.find("max9296_preflight_prepare_locked")
        fsync_contract = admission.find("max9296_update_shared_fsync_locked")
        if fsync_contract < 0:
            fsync_contract = admission.find("max9296_configure_shared_fsync_locked")
        if preflight < 0 or fsync_contract < 0 or preflight > fsync_contract:
            failures.append(
                f"{admission_name} publishes FSYNC before exposure preflight"
            )

    forbidden_worker_tokens = (
        "AP1302_REG_AE_CTRL",
        "AP1302_REG_AWB_CTRL",
        "AP1302_REG_LSC_CTRL",
        "max9296_apply_cached_controls(sensor)",
        "0x5002",
        "0x5100",
        "0x54a0",
    )
    for token in forbidden_worker_tokens:
        if token in enable_worker:
            failures.append(f"enable worker still rewrites controls after output: {token}")

    if re.search(r"0x510a", source, re.I):
        failures.append("unsafe AP1302 0x510A manual-WB register was introduced")

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}", file=sys.stderr)
        return 1

    print("PASS: 360p modes, exposure warning, and common zoom-factor contracts")
    return 0


if __name__ == "__main__":
    try:
        status = main()
    except LookupError as error:
        print(f"FAIL: {error}", file=sys.stderr)
        status = 1
    raise SystemExit(status)
