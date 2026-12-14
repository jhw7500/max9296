#!/usr/bin/env python3
"""Contract tests for the MAX9296 pre-GStreamer prepare lifecycle.

The small model fixes the ownership semantics independently of the kernel
implementation.  Source checks then make sure the driver exposes the same
contract; target tests remain the authority for hardware concurrency.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "max9296.c"
DTS = ROOT / "docs" / "imx8mp-evk.dts"
PREPARE_DOC = ROOT / "docs" / "parallel-prepare-v1.md"

# The v1 status line, held explicitly. Comparing the driver against the document
# catches one of them drifting, but both are artifacts a single commit can change
# together, and agreement alone would then permit the positional break this
# pins. A deliberate v1 extension edits this tuple too -- which is the review it
# deserves, since the set has already grown twice without one (02c014a added
# worker_errno, 1108e57 added crop_enable, both by insertion).
V1_STATUS_KEYS = (
    "state",
    "generation",
    "epoch",
    "mode",
    "table",
    "width",
    "height",
    "fps",
    "code",
    "enable",
    "crop_enable",
    "errno",
    "worker_errno",
    "lease",
    "match",
)


def _mode_ceilings() -> dict[tuple[int, int], int]:
    """The per-mode fps ceiling, read from the header that defines it.

    Hardcoding it here is how this model came to reject 720p above 30 FPS long
    after the driver raised that ceiling to 60: the doc and the code moved and
    the executable model did not. Read max9296_mode_max_fps() instead, and stop
    loudly if it no longer has the shape this reads.
    """
    header = (ROOT / "max9296_360p_policy.h").read_text(encoding="utf-8")
    body = re.search(r"max9296_mode_max_fps\([^)]*\)\s*\{(.*?)\n\}", header, re.S)
    if not body:
        raise ValueError("max9296_mode_max_fps is no longer locatable")
    macros = {
        name: int(value)
        for name, value in re.findall(
            r"^#define (MAX9296_\w+)\s+(\d+)U?$", header, re.M
        )
    }

    def resolve(token: str) -> int:
        if token in macros:
            return macros[token]
        bare = token[:-1] if token.endswith("U") else token
        if bare.isdigit():
            return int(bare)
        raise ValueError(f"cannot resolve the fps ceiling {token!r}")

    ceilings: dict[tuple[int, int], int] = {}
    for height, widths, ceiling in re.findall(
        r"if \(height == (\d+)U && \(width == (\d+U(?: \|\| width == \d+U)*)\)\)\s*"
        r"return (\w+);",
        body.group(1),
    ):
        for width in re.findall(r"(\d+)U", widths):
            ceilings[(int(width), int(height))] = resolve(ceiling)
    if len(ceilings) != 6:
        raise ValueError(
            f"expected six geometry/ceiling pairs in max9296_mode_max_fps, read "
            f"{len(ceilings)}"
        )
    return ceilings


MODE_CEILINGS = _mode_ceilings()


def parse_prepare_command(text: str) -> tuple[int, ...]:
    """Executable model of the strict, whitespace-delimited v1 grammar."""
    stripped = text.strip()
    fields = re.split(r"[ \t]+", stripped) if stripped else []
    if fields == ["0"]:
        return (0,)
    if len(fields) != 6 or fields[0] != "1":
        raise ValueError("syntax")
    if any(not field.isascii() or not field.isdecimal() for field in fields[1:]):
        raise ValueError("unsigned decimal fields only")

    generation, width, height, fps, enable = map(int, fields[1:])
    if generation == 0 or generation > (1 << 64) - 1:
        raise ValueError("generation")
    if fps < 1 or fps > FPS_HARD_MAX:
        raise ValueError("fps")
    if (width, height) in ((2560, 720), (3840, 1080), (1280, 360)):
        if enable != 3:
            raise ValueError("dual mask")
    elif (width, height) in ((1280, 720), (1920, 1080), (640, 360)):
        if enable not in (1, 2):
            raise ValueError("single mask")
    else:
        raise ValueError("tuple")
    return (1, generation, width, height, fps, enable)


@dataclass
class Board:
    users: int = 0
    epoch: int = 0
    resets: int = 0
    fsync_pulses: int = 0
    des_writes: int = 0
    epoch_guarded: bool = False
    cameras: list[Camera] = field(default_factory=list)
    reset_owner_bound: bool = False
    reset_requested: bool = False
    reset_direction: str = "input"
    reset_asserted: bool = False
    reset_direction_output_calls: int = 0

    def target_epoch(self) -> int:
        return self.epoch + (1 if self.users == 0 else 0)

    def configure_fsync(self, owner: Camera, fps: int, bind: bool) -> bool:
        target = self.target_epoch()
        for camera in self.cameras:
            if (
                camera.fsync_contract_epoch == target
                and camera.fsync_contract_fps != fps
            ):
                return False
        if bind:
            owner.fsync_contract_epoch = target
            owner.fsync_contract_fps = fps
        for camera in self.cameras:
            camera.fps = fps
            # The driver stores no runtime fingerprint: sysfs_prepare_show()
            # re-derives it from READ_ONCE(sensor->fps) every read, so a peer
            # whose rate this just rewrote reports match=0 against its own
            # request. Rewriting every camera's runtime identity here keeps the
            # model from certifying a match the driver would refuse.
            # Rewrite the identity only. max9296_configure_shared_fsync_locked()
            # does WRITE_ONCE(peer->fps, fps) and calls nothing that marks the
            # peer stale -- max9296_mark_prepare_stale_locked() is reached only
            # from max9296_s_frame_interval(), on the calling sensor. Going
            # through rewrite_runtime() here would transition the peer's
            # prepare_state, which the driver never does.
            if camera.runtime_fingerprint is not None:
                camera.runtime_fingerprint = (
                    *camera.runtime_fingerprint[:2],
                    fps,
                    camera.runtime_fingerprint[3],
                )
        return True

    def physical_fsync_fps(self) -> int:
        contracts = {
            camera.fsync_contract_fps
            for camera in self.cameras
            if camera.fsync_contract_epoch == self.epoch
        }
        assert len(contracts) <= 1
        if contracts:
            return contracts.pop()
        return self.cameras[0].fps if self.cameras else 0

    def get(self) -> None:
        if self.users == 0:
            self._configure_reset_for_transition()
            self.epoch += 1
            self.resets += 1
            self.reset_asserted = False
        self.users += 1

    def put(self) -> None:
        assert self.users > 0
        self.users -= 1
        if self.users == 0:
            self._configure_reset_for_transition()
            self.epoch += 1
            if not self.reset_owner_bound:
                self.reset_requested = False

    def invalidate(self) -> None:
        assert not self.epoch_guarded
        self.epoch += 1

    def probe_reset_owner(self) -> None:
        """Cold probe asserts reset; an active-domain rebind requests ASIS."""
        if self.users == 0:
            self.reset_direction = "output"
            self.reset_asserted = True
            self.reset_direction_output_calls += 1
        self.reset_requested = True
        self.reset_owner_bound = True

    def probe_non_owner(self) -> None:
        """The DTS non-owner has no reset descriptor and cannot change the net."""
        return

    def unbind_reset_owner(self) -> None:
        self.reset_owner_bound = False
        if self.users == 0:
            self.reset_requested = False

    def _configure_reset_for_transition(self) -> None:
        if self.reset_requested:
            self.reset_direction = "output"
            self.reset_asserted = True
            self.reset_direction_output_calls += 1


def _preview_window() -> tuple[int, int, int, int]:
    """The high-fps window and the output size it applies to, from the header.

    Retyping them is the stand-in this suite exists to remove. The identity test
    drives production but never compares it against this re-derivation, so a
    moved threshold would part the two in silence. Read them instead, and fail
    loudly if the predicate no longer has the shape this reads.
    """
    header = (ROOT / "max9296_360p_policy.h").read_text(encoding="utf-8")
    window = re.search(
        r"max9296_preview_uses_high_fps\(unsigned int fps\)\s*\{\s*"
        r"return fps > (\d+)U && fps <= MAX9296_FPS_HARD_MAX;",
        header,
    )
    hard_max = re.search(r"^#define MAX9296_FPS_HARD_MAX (\d+)U$", header, re.M)
    output = re.search(
        r"max9296_preview_output_uses_high_fps\([^)]*\)\s*\{\s*"
        r"return width == (\d+)U && height == (\d+)U",
        header,
    )
    if not (window and output and hard_max):
        raise ValueError(
            "the high-fps window or its output size no longer has the shape this "
            "model reads out of max9296_360p_policy.h"
        )
    return (
        int(window.group(1)),
        int(hard_max.group(1)),
        int(output.group(1)),
        int(output.group(2)),
    )


def _exposure_safe_max() -> int:
    """MAX9296_EXPOSURE_SAFE_MAX_FPS lives in max9296.c, not in a header."""
    match = re.search(
        r"^#define MAX9296_EXPOSURE_SAFE_MAX_FPS (\d+)$",
        SOURCE.read_text(encoding="utf-8"),
        re.M,
    )
    if not match:
        raise ValueError(
            "MAX9296_EXPOSURE_SAFE_MAX_FPS is no longer a plain #define in max9296.c"
        )
    return int(match.group(1))


WINDOW_LOW, WINDOW_HIGH, WINDOW_WIDTH, WINDOW_HEIGHT = _preview_window()
EXPOSURE_SAFE_MAX = _exposure_safe_max()
FPS_HARD_MAX = WINDOW_HIGH  # MAX9296_FPS_HARD_MAX, read from the header


def hardware_identity(fingerprint: tuple[int, int, int, int] | None) -> tuple | None:
    """The axes max9296_fingerprint_equal() compares -- raw fps is not one.

    Two rates that program the same registers are the same hardware, which is
    what lets a cadence change reuse an initialized epoch. The driver compares
    the programmed preview ceiling and whether the exposure seed is capped in
    place of the rate; this mirrors both from the tuple the model carries.

    The thresholds come from production. The SHAPE of the two derivations does
    not: this is a re-derivation like the rest of the model, and nothing
    compares it against max9296_fingerprint_equal(). What
    tests/max9296_fingerprint_identity_test.py binds is production to its own
    behaviour, not production to this function.

    None means "no fingerprint yet", which is every axis unknown and therefore
    equal to nothing -- the `!=` this replaced treated it the same way.
    """
    if fingerprint is None:
        return None
    width, height, fps, enable = fingerprint
    dual = enable == 3
    output_width = width // 2 if dual else width
    programmed_ceiling = (
        fps << 8
        if output_width == WINDOW_WIDTH
        and height == WINDOW_HEIGHT
        and WINDOW_LOW < fps <= WINDOW_HIGH
        else 0
    )
    seed_capped = fps > EXPOSURE_SAFE_MAX
    return (width, height, enable, programmed_ceiling, seed_capped)


@dataclass
class Camera:
    board: Board
    state: str = "idle"
    lease: bool = False
    # Mirrors sensor->prepare_lease_reserved: whether the bind that took
    # this lease created the reservation or found one already bound.
    lease_reserved: bool = False
    power_count: int = 0
    generation: int = 0
    lease_generation: int = 0
    initialized_epoch: int = 0
    hardware_valid: bool = False
    stream_commit_epoch: int = 0
    streaming: bool = False
    dying: bool = False
    releasing: bool = False
    timeout_pending: bool = False
    timeout_running: bool = False
    firmware_loads: int = 0
    hardware_fingerprint: tuple[int, int, int, int] | None = None
    request_fingerprint: tuple[int, int, int, int] | None = None
    runtime_fingerprint: tuple[int, int, int, int] | None = None
    fps: int = 30
    fsync_contract_epoch: int = -1
    fsync_contract_fps: int = 0

    def __post_init__(self) -> None:
        self.board.cameras.append(self)

    def drain_timeout_sync(self) -> None:
        """Mirror cancel_delayed_work_sync before request fields are mutated."""
        if self.timeout_running:
            self.finish_timeout()
        self.timeout_pending = False
        assert not self.timeout_running

    def arm_timeout(self) -> None:
        assert not self.timeout_pending and not self.timeout_running
        self.timeout_pending = True

    def begin_timeout(self) -> None:
        assert self.timeout_pending and not self.timeout_running
        self.timeout_pending = False
        self.timeout_running = True

    def finish_timeout(self) -> None:
        if not self.timeout_running:
            return
        self.timeout_running = False
        if (
            not self.dying
            and self.lease
            and self.power_count == 0
            and self.state in ("ready", "stale")
            and self.generation == self.lease_generation
        ):
            self.releasing = True
            self.release_lease("expired")
            self.releasing = False

    def prepare(
        self,
        succeeds: bool = True,
        generation: int = 1,
        fingerprint: tuple[int, int, int, int] = (2560, 720, 30, 3),
    ) -> None:
        self.drain_timeout_sync()
        assert not self.lease
        prior = (self.fsync_contract_epoch, self.fsync_contract_fps)
        assert self.board.configure_fsync(self, fingerprint[2], bind=True)
        self.lease_reserved = (
            self.fsync_contract_epoch,
            self.fsync_contract_fps,
        ) != prior
        self.adopt_or_acquire()
        self.lease = True
        self.generation = generation
        self.lease_generation = generation
        self.request_fingerprint = fingerprint
        self.runtime_fingerprint = fingerprint
        self.state = "preparing"
        if succeeds:
            self.firmware_loads += 1
            self.state = "ready"
            self.initialized_epoch = self.board.epoch
            self.hardware_valid = True
            self.hardware_fingerprint = fingerprint
            self.arm_timeout()
        else:
            self.state = "failed"
            if self.lease_reserved:
                self.drop_fsync_contract()
            self.lease_reserved = False
            self.lease = False
            self.board.put()

    def request_prepare(
        self,
        generation: int,
        fingerprint: tuple[int, int, int, int],
        arm_succeeds: bool = True,
    ) -> str:
        """Model renewal, expired-current reuse, and stale rejection."""
        self.drain_timeout_sync()
        if self.dying:
            return "enodev"
        if self.streaming or self.releasing:
            return "ebusy"
        if (
            self.generation == generation
            and self.request_fingerprint is not None
            and self.request_fingerprint != fingerprint
        ):
            if self.lease:
                self.arm_timeout()
            return "estale"
        if self.hardware_current() and hardware_identity(
            self.hardware_fingerprint
        ) != hardware_identity(fingerprint):
            if self.lease:
                self.arm_timeout()
            return "estale"

        held = self.lease
        prior = (self.fsync_contract_epoch, self.fsync_contract_fps)
        if not self.board.configure_fsync(self, fingerprint[2], bind=True):
            if self.lease:
                self.arm_timeout()
            return "estale"
        took = (self.fsync_contract_epoch, self.fsync_contract_fps) != prior
        # Mirrors the driver's two binds: a fresh lease assigns, a lease already
        # held merges, so an idempotent re-bind cannot drop ownership it has.
        if held:
            self.lease_reserved |= took
        else:
            self.lease_reserved = took

        if not self.lease:
            self.adopt_or_acquire()
            self.lease = True
        self.generation = generation
        self.lease_generation = generation
        self.request_fingerprint = fingerprint
        self.runtime_fingerprint = fingerprint
        if not self.hardware_current():
            self.firmware_loads += 1
            self.hardware_valid = True
            self.initialized_epoch = self.board.epoch
            self.hardware_fingerprint = fingerprint
        self.state = "ready"
        if not arm_succeeds:
            if self.lease_reserved:
                self.drop_fsync_contract()
            self.lease_reserved = False
            self.lease = False
            self.state = "failed"
            self.board.put()
            return "ebusy"
        self.arm_timeout()
        return "ready"

    def set_frame_interval(self, fps: int) -> str:
        old_fps = self.fps
        if not self.board.configure_fsync(self, fps, bind=False):
            assert self.fps == old_fps
            return "estale"
        if self.runtime_fingerprint is not None and self.runtime_fingerprint[2] != fps:
            self.rewrite_runtime(
                (*self.runtime_fingerprint[:2], fps, self.runtime_fingerprint[3])
            )
        return "ok"

    def rewrite_runtime(
        self, fingerprint: tuple[int, int, int, int], active: bool = True
    ) -> None:
        if not active or self.runtime_fingerprint == fingerprint:
            return
        self.runtime_fingerprint = fingerprint
        if self.state in ("ready", "consumed"):
            self.state = "stale"

    def rearm_timeout(self, generation: int | None = None) -> bool:
        """A running old callback drains before mutable request revalidation."""
        self.drain_timeout_sync()
        if (
            self.dying
            or not self.lease
            or self.power_count != 0
            or self.state not in ("ready", "stale")
            or self.generation != self.lease_generation
        ):
            return False
        if generation is not None:
            self.generation = generation
            self.lease_generation = generation
        self.arm_timeout()
        return True

    def power_on(self) -> None:
        if self.power_count == 0:
            if self.lease:
                self.timeout_pending = False
                self.lease = False
                self.lease_reserved = False
                if self.state != "stale":
                    self.state = "consumed"
            else:
                self.board.get()
        self.power_count += 1

    def adopt_or_acquire(self) -> bool:
        """Take the lease, adopting a leaked V4L2 power reference if present.

        The vendor ISI capture driver calls s_power(1) but never s_power(0)
        (imx8-isi-cap.c has no s_power,0 call at all), so an idle instance can
        hold references that nobody will ever release.  Such a reference has no
        owner, so prepare reclassifies it as its own lease instead of adding a
        second global user - the board never sees a power transition and the
        retained hardware stays valid for warm reuse.
        """
        if self.power_count:
            self.power_count = 0
            return True
        self.board.get()
        return False

    def power_off(self) -> None:
        assert self.power_count > 0
        self.power_count -= 1
        if self.power_count == 0:
            self.board.put()

    def release_lease(self, state: str) -> None:
        if self.lease:
            self.timeout_pending = False
            self.lease = False
            self.state = state
            # Cancel and expiry both land here, and both give the cadence back
            # with the lease (#88) -- but only the reservation this lease
            # created. A reservation that predates it, such as one a failed
            # STREAMOFF retained while its output may still be live, is not
            # this lease's to return.
            if self.lease_reserved:
                self.drop_fsync_contract()
            self.lease_reserved = False
            self.board.put()

    def hardware_current(self) -> bool:
        return self.hardware_valid and self.initialized_epoch == self.board.epoch

    def prepare_status_matches(self) -> bool:
        return (
            self.hardware_current()
            and self.runtime_fingerprint == self.request_fingerprint
            and hardware_identity(self.hardware_fingerprint)
            == hardware_identity(self.runtime_fingerprint)
        )

    def drop_fsync_contract(self) -> None:
        self.fsync_contract_epoch = -1
        self.fsync_contract_fps = 0

    def stream_current(self) -> bool:
        return (
            not self.dying
            and self.streaming
            and self.hardware_current()
            and self.stream_commit_epoch == self.board.epoch
        )

    def commit_stream(self, remove_before_final_gate: bool = False) -> bool:
        if remove_before_final_gate:
            self.dying = True
        self.board.epoch_guarded = True
        if self.dying:
            self.board.epoch_guarded = False
            return False
        self.streaming = True
        self.stream_commit_epoch = self.board.epoch
        self.board.epoch_guarded = False
        return True

    def stop_stream(self) -> None:
        """STREAMOFF releases the reservation only when it ended a stream."""
        was_streaming = self.streaming
        self.streaming = False
        self.stream_commit_epoch = 0
        if was_streaming:
            self.drop_fsync_contract()

    def stream_on_admission(
        self, request_lock_available: bool, sensor_lock_available: bool
    ) -> str:
        if self.dying:
            return "enodev"
        if (
            self.state == "preparing"
            or self.releasing
            or not request_lock_available
            or not sensor_lock_available
        ):
            return "ebusy"
        return "admitted"

    def pulse_fsync(self, invalidate_before_final_gate: bool = False) -> None:
        # An unlocked preliminary DONE/current observation is not authority.
        _preliminary = self.stream_current()
        if invalidate_before_final_gate:
            self.board.invalidate()
        self.board.epoch_guarded = True
        if self.stream_current():
            self.board.fsync_pulses += 1
        self.board.epoch_guarded = False

    def write_des_output(self, invalidate_before_final_gate: bool = False) -> None:
        _preliminary = self.stream_current()
        if invalidate_before_final_gate:
            self.board.invalidate()
        self.board.epoch_guarded = True
        if self.stream_current():
            self.board.des_writes += 1
        self.board.epoch_guarded = False

    def remove(self) -> None:
        self.dying = True
        self.drain_timeout_sync()
        if self.lease:
            self.lease = False
            self.board.put()
        elif self.power_count:
            self.power_count = 0
            self.board.put()


def check_model(failures: list[str]) -> None:
    # Crop enable changes hardware replay semantics even when every format/FPS
    # field stays equal, so it is part of the prepared hardware identity.
    crop_off_identity = (640, 360, 120, 1, False)
    crop_on_identity = (640, 360, 120, 1, True)
    if crop_off_identity == crop_on_identity:
        failures.append("crop enable must participate in prepare identity")

    valid_commands = (
        "0\n",
        "1 1 2560 720 30 3\n",
        "1 2 3840 1080 30 3",
        "1 3 1280 720 1 1",
        "1 4 1280 720 30 2",
        "1 5 1920 1080 30 1",
        "1 6 1920 1080 30 2",
        "1 7 1280 360 120 3",
        "1 8 640 360 120 1",
        "1 9 640 360 120 2",
        # 720p above 30 is the range the ABI table used to deny and the driver
        # has allowed since 2.12; the boundary is MAX9296_HD_MAX_FPS.
        "1 10 1280 720 31 1",
        "1 11 1280 720 60 1",
        "1 12 2560 720 60 3",
        # Above the mode's max_fps is no longer a parse failure (#122): the
        # driver warns and proceeds up to MAX9296_FPS_HARD_MAX.
        "1 13 2560 720 101 3",
        "1 14 3840 1080 31 3",
        "1 15 1920 1080 120 2",
        "1 18446744073709551615 2560 720 30 3",
    )
    for command in valid_commands:
        try:
            parse_prepare_command(command)
        except ValueError:
            failures.append(f"valid prepare command rejected by model: {command!r}")

    invalid_commands = (
        "",
        "00",
        "0 1",
        "1",
        "1 1 2560 720 30",
        "1 1 2560 720 30 3 trailing",
        "1 0 2560 720 30 3",
        "1 -1 2560 720 30 3",
        "1 +1 2560 720 30 3",
        "1 18446744073709551616 2560 720 30 3",
        "1 1 4294967296 720 30 3",
        "1 1 2560 4294967296 30 3",
        "1 1 2560 720 0 3",
        # MAX9296_FPS_HARD_MAX is the AR0234 rating, 120 fps (#122).
        "1 1 2560 720 121 3",
        "1 1 640 360 121 1",
        "1 1 2560 720 255 3",
        "1 1 640 360 255 1",
        "1 1 1920 1080 4294967295 1",
        "1 1 2560 720 30 1",
        "1 1 1280 720 30 3",
        "1 1 1280 360 30 1",
        "1 1 640 360 30 3",
        "1 1 640 480 30 1",
        "1 1 2560 720 30 3\n2",
        "1 1 2560 720 30 3\x00ignored",
    )
    for command in invalid_commands:
        try:
            parse_prepare_command(command)
        except ValueError:
            pass
        else:
            failures.append(f"invalid prepare command accepted by model: {command!r}")

    board = Board()
    cam = Camera(board)
    cam.prepare()
    if (board.users, board.resets, cam.lease) != (1, 1, True):
        failures.append("prepare must own one global user and run first reset")
    cam.power_on()
    if (board.users, cam.power_count, cam.lease, cam.state) != (
        1,
        1,
        False,
        "consumed",
    ):
        failures.append("first s_power must transfer, not duplicate, the lease")
    cam.power_on()
    cam.power_off()
    cam.power_off()
    if board.users != 0:
        failures.append("last local close must return exactly one global user")

    board = Board()
    leaked = Camera(board)
    leaked.prepare()
    leaked.power_on()
    if (board.users, leaked.power_count, leaked.lease) != (1, 1, False):
        failures.append("model precondition: transfer must leave one V4L2 reference")
    if leaked.request_prepare(9, (2560, 720, 30, 3)) == "ebusy":
        failures.append("an idle leaked power reference must not reject prepare")
    if board.users != 1:
        failures.append("adoption must not add a second global user")
    if leaked.power_count != 0 or not leaked.lease:
        failures.append("adoption must convert the leaked reference into the lease")
    if leaked.firmware_loads != 1:
        failures.append("adoption keeps the epoch, so it must not reload firmware")

    board = Board()
    busy = Camera(board)
    busy.prepare()
    busy.power_on()
    busy.streaming = True
    if busy.request_prepare(10, (2560, 720, 30, 3)) != "ebusy":
        failures.append("an actively streaming owner must still reject prepare")

    board = Board()
    left, right = Camera(board), Camera(board)
    left.prepare()
    right.prepare()
    if (board.users, board.resets) != (2, 1):
        failures.append("two prepares must share one reset and own two users")
    left.begin_timeout()
    left.finish_timeout()
    if not left.hardware_current():
        failures.append("peer-retained power must preserve expired hardware validity")
    right.power_on()
    if board.users != 1:
        failures.append("expiry must not power off a peer-owned camera domain")
    right.power_off()
    if left.hardware_current():
        failures.append("final power-off epoch must invalidate expired hardware")

    board = Board()
    failed = Camera(board)
    failed.prepare(succeeds=False)
    if board.users != 0 or failed.lease:
        failures.append("failed prepare must return its unused lease")

    board = Board()
    renewed = Camera(board)
    renewed.prepare(generation=11)
    if not renewed.rearm_timeout(generation=12) or board.users != 1:
        failures.append("pending expiry must drain and rearm without duplicating ownership")
    if (renewed.generation, renewed.lease_generation) != (12, 12):
        failures.append("renewal must publish new generation only after old work drains")
    renewed.begin_timeout()  # old callback is now running and waiting for the lock
    if renewed.rearm_timeout(generation=13):
        failures.append("renewal must revalidate after a running old callback drains")
    renewed.prepare(generation=13)
    if renewed.timeout_running or not renewed.timeout_pending or board.users != 1:
        failures.append("old callback must be gone before a renewed lease is published")

    preparing = Camera(Board())
    preparing.state = "preparing"
    if preparing.stream_on_admission(False, False) != "ebusy":
        failures.append("STREAMON must return busy instead of waiting through prepare")
    preparing.releasing = True
    preparing.state = "ready"
    if preparing.stream_on_admission(True, False) != "ebusy":
        failures.append("STREAMON must return busy instead of waiting through release")
    preparing.releasing = False
    if preparing.stream_on_admission(False, True) != "ebusy":
        failures.append("STREAMON must be gated during drain-before-PREPARING window")
    preparing.dying = True
    if preparing.stream_on_admission(False, False) != "enodev":
        failures.append("dying must take precedence over contended STREAMON")

    removed_before_commit = Camera(Board())
    removed_before_commit.hardware_valid = True
    removed_before_commit.initialized_epoch = removed_before_commit.board.epoch
    if removed_before_commit.commit_stream(remove_before_final_gate=True):
        failures.append("removal racing final STREAMON admission must prevent commit")

    gated = Camera(Board())
    gated.prepare()
    gated.power_on()
    gated.commit_stream()
    gated.pulse_fsync()
    gated.write_des_output()
    if (gated.board.fsync_pulses, gated.board.des_writes) != (1, 1):
        failures.append("current committed stream must reach FSYNC and DES output")
    gated.pulse_fsync(invalidate_before_final_gate=True)
    gated.write_des_output()
    if (gated.board.fsync_pulses, gated.board.des_writes) != (1, 1):
        failures.append("stale DONE bits after epoch advance must produce no writes")

    board = Board()
    cancelled = Camera(board)
    cancelled.prepare()
    cancelled.release_lease("idle")
    if board.users != 0:
        failures.append("prepare=0 must return an unused lease")

    # The cadence goes back with the lease (#88). A keeper holds the epoch alive
    # so that the release itself, not an epoch advance, is what frees it.
    board = Board()
    keeper, cancelled = Camera(board), Camera(board)
    keeper.power_on()
    cancelled.prepare(fingerprint=(2560, 720, 60, 3))
    bound = cancelled.fsync_contract_epoch
    cancelled.release_lease("idle")
    if cancelled.fsync_contract_epoch == bound:
        failures.append("a cancelled prepare kept the reservation it took")
    if keeper.set_frame_interval(30) != "ok":
        failures.append("a cancelled prepare must stop blocking peer cadence")

    # An expired lease reaches the same release by its own path.
    board = Board()
    keeper, expired = Camera(board), Camera(board)
    keeper.power_on()
    expired.prepare(fingerprint=(2560, 720, 60, 3))
    bound = expired.fsync_contract_epoch
    expired.begin_timeout()
    expired.finish_timeout()
    if expired.fsync_contract_epoch == bound:
        failures.append("an expired lease kept the reservation it took")

    # An identical re-request under a lease already held re-binds the same pair
    # and therefore changes nothing. Ownership must survive that: with `=` the
    # no-op bind would record "took nothing", and the cancel after it would
    # leave the reservation stranded exactly as before #88.
    board = Board()
    keeper, renewed = Camera(board), Camera(board)
    keeper.power_on()
    renewed.prepare(fingerprint=(2560, 720, 60, 3))
    bound = renewed.fsync_contract_epoch
    if renewed.request_prepare(91, (2560, 720, 60, 3)) != "ready":
        failures.append("an identical re-request under a held lease must be accepted")
    renewed.release_lease("idle")
    if renewed.fsync_contract_epoch == bound:
        failures.append("an idempotent re-request erased the reservation it owned")

    # The unarmed-failure path carries the same rule: a prepare that could not
    # publish its expiry owner returns only what its own bind took.
    board = Board()
    keeper, unowned = Camera(board), Camera(board)
    keeper.power_on()
    retained = board.target_epoch()
    unowned.fsync_contract_epoch = retained
    unowned.fsync_contract_fps = 60
    if unowned.request_prepare(92, (2560, 720, 60, 3), arm_succeeds=False) != "ebusy":
        failures.append("an unarmable prepare must report busy")
    if unowned.fsync_contract_epoch != retained:
        failures.append("an unarmable prepare returned a reservation it never took")

    # The converse is what makes those releases safe: a reservation the lease
    # did not create is not the lease's to return. This stands in for a
    # STREAMOFF whose disable write failed -- it keeps its reservation on
    # purpose, because output may still be live -- followed by a warm-reuse
    # prepare at the same rate, which re-binds the identical pair and
    # reprograms nothing. Releasing on the lease alone would hand the peer a
    # cadence change under that output.
    board = Board()
    keeper, reuser = Camera(board), Camera(board)
    keeper.power_on()
    retained = board.target_epoch()
    reuser.fsync_contract_epoch = retained
    reuser.fsync_contract_fps = 60
    reuser.prepare(fingerprint=(2560, 720, 60, 3))
    reuser.release_lease("idle")
    if reuser.fsync_contract_epoch != retained:
        failures.append("cancel returned a reservation its lease never took")
    if keeper.set_frame_interval(30) != "estale":
        failures.append("a retained reservation must still refuse a peer cadence change")

    board = Board()
    leased = Camera(board)
    leased.prepare()
    leased.remove()
    if board.users != 0:
        failures.append("remove must reconcile a driver-owned lease")

    board = Board()
    owned = Camera(board)
    owned.power_on()
    owned.remove()
    if board.users != 0:
        failures.append("remove must reconcile a V4L2-owned power reference")

    board = Board()
    first = Camera(board)
    tuple_a = (1280, 720, 30, 1)
    tuple_b = (1280, 720, 30, 2)
    if first.request_prepare(41, tuple_a) != "ready":
        failures.append("fresh valid prepare request must reach READY")
    first_loads = first.firmware_loads
    if first.request_prepare(41, tuple_a) != "ready":
        failures.append("same generation and tuple must be idempotent")
    if first.request_prepare(42, tuple_a) != "ready":
        failures.append("new generation with the same tuple must renew")
    if first.firmware_loads != first_loads or board.users != 1:
        failures.append("same-hardware renewal must not reload or duplicate power")
    if first.request_prepare(42, tuple_b) != "estale":
        failures.append("one generation must not be rebound to another tuple")
    if first.request_prepare(43, tuple_b) != "estale":
        failures.append("same-epoch hardware tuple switch must be ESTALE")
    if not first.timeout_pending:
        failures.append("rejected mismatch must preserve the old lease expiry")

    board = Board()
    keeper, expired = Camera(board), Camera(board)
    keeper.prepare(generation=50)
    expired.prepare(generation=51, fingerprint=tuple_a)
    expired.begin_timeout()
    expired.finish_timeout()
    expired_loads = expired.firmware_loads
    resets = board.resets
    if expired.request_prepare(52, tuple_a) != "ready":
        failures.append("expired current hardware must be reusable while a peer owns power")
    if (
        expired.firmware_loads != expired_loads
        or board.resets != resets
        or board.users != 2
    ):
        failures.append("expired-current reuse must acquire one user without reset/reload")

    unchanged = Camera(Board())
    unchanged.prepare(generation=60, fingerprint=tuple_a)
    unchanged.rewrite_runtime(tuple_a)
    if unchanged.state != "ready":
        failures.append("identical ACTIVE rewrite must preserve prepare readiness")
    unchanged.rewrite_runtime(tuple_b, active=False)
    if unchanged.state != "ready":
        failures.append("TRY format must not invalidate prepare readiness")
    unchanged.rewrite_runtime(tuple_b)
    if unchanged.state != "stale":
        failures.append("changed ACTIVE hardware value must mark prepare stale")
    unchanged.power_on()
    if unchanged.state != "stale":
        failures.append("lease transfer must not erase a detected stale tuple")

    board = Board()
    owner, peer = Camera(board), Camera(board)
    common_60 = (2560, 720, 60, 3)
    if owner.request_prepare(70, common_60) != "ready":
        failures.append("first shared-FSYNC prepare must reserve a common 60 fps")
    if peer.fps != 60:
        failures.append("first common-FPS prepare must propagate cadence to idle peer")
    if peer.request_prepare(70, common_60) != "ready":
        failures.append("both default-30 peers must transition to common 60 fps")
    if (
        owner.request_fingerprint[2],
        peer.request_fingerprint[2],
        board.physical_fsync_fps(),
    ) != (60, 60, 60):
        failures.append("READY status FPS and physical shared cadence must agree")
    if not owner.prepare_status_matches() or not peer.prepare_status_matches():
        failures.append("common-FPS peers must both report a matching READY tuple")

    board = Board()
    owner, peer = Camera(board), Camera(board)
    common_30 = (2560, 720, 30, 3)
    if owner.request_prepare(80, common_30) != "ready":
        failures.append("shared-FSYNC baseline prepare failed")
    before = (
        peer.generation,
        peer.request_fingerprint,
        peer.runtime_fingerprint,
        peer.fps,
        peer.state,
    )
    if peer.request_prepare(81, common_60) != "estale":
        failures.append("shared-FSYNC 30/60 prepare mismatch must be rejected")
    after = (
        peer.generation,
        peer.request_fingerprint,
        peer.runtime_fingerprint,
        peer.fps,
        peer.state,
    )
    if after != before:
        failures.append("shared-FSYNC mismatch mutated requester live/request state")
    if board.physical_fsync_fps() != 30:
        failures.append("rejected peer mismatch changed physical cadence")

    # The reservation follows the hardware epoch, not just the temporary
    # prepare lease.  A consumed or streaming peer must therefore protect the
    # physical cadence exactly like a still-leased READY peer.
    owner.power_on()
    before = (
        peer.generation,
        peer.request_fingerprint,
        peer.runtime_fingerprint,
        peer.fps,
        peer.state,
    )
    if peer.request_prepare(82, common_60) != "estale":
        failures.append("consumed shared-FSYNC peer must reject 30/60 mismatch")
    if (
        peer.generation,
        peer.request_fingerprint,
        peer.runtime_fingerprint,
        peer.fps,
        peer.state,
    ) != before:
        failures.append("consumed-peer rejection mutated requester state")
    if not owner.commit_stream():
        failures.append("shared-FSYNC owner stream setup failed in model")
    if peer.request_prepare(83, common_60) != "estale":
        failures.append("streaming shared-FSYNC peer must reject 30/60 mismatch")

    # A single probed side still owns and enforces its cadence.  The same
    # command remains valid; a conflicting new request in the epoch does not.
    board = Board()
    only = Camera(board)
    if only.request_prepare(84, common_60) != "ready":
        failures.append("single-side prepare must not require a resolved peer")
    if board.physical_fsync_fps() != 60 or not only.prepare_status_matches():
        failures.append("single-side physical cadence/status must match")
    if only.request_prepare(85, common_30) != "estale":
        failures.append("single-side current-epoch cadence switch must be ESTALE")

    # A request that initialized hardware but could not publish its expiry
    # owner is FAILED/unowned.  Its per-instance reservation must not pin the
    # shared cadence while another user keeps the epoch alive.
    board = Board()
    keeper, unarmed = Camera(board), Camera(board)
    keeper.power_on()
    if unarmed.request_prepare(86, common_60, arm_succeeds=False) != "ebusy":
        failures.append("unarmed shared-FSYNC prepare must report busy")
    if unarmed.fsync_contract_epoch == board.epoch:
        failures.append("unarmed prepare retained a current FSYNC reservation")
    if keeper.set_frame_interval(30) != "ok":
        failures.append("failed/unowned prepare must not block peer cadence")

    board = Board()
    owner, peer = Camera(board), Camera(board)
    if owner.set_frame_interval(60) != "ok" or (owner.fps, peer.fps) != (60, 60):
        failures.append("legacy non-prepare FPS update must propagate to shared peer")
    if peer.set_frame_interval(30) != "ok" or (owner.fps, peer.fps) != (30, 30):
        failures.append("unbound shared FPS must remain reconfigurable")
    owner.request_prepare(90, common_30)
    before = (owner.fps, peer.fps)
    if peer.set_frame_interval(60) != "estale" or (owner.fps, peer.fps) != before:
        failures.append("bound shared cadence must reject conflicting V4L2 FPS")

    # A reservation protects one shared pulse train, so it is needed while its
    # instance streams -- not until the board loses power.  The hardware epoch it
    # is keyed to does not advance while the vendor capture driver holds its power
    # reference, so keying the lifetime to the epoch bound a rate until the module
    # was unbound.  Both sides stopping must free the cadence; a peer that still
    # streams must keep refusing it.
    common_20 = (2560, 720, 20, 3)
    board = Board()
    first, second = Camera(board), Camera(board)
    first.request_prepare(100, common_30)
    second.request_prepare(101, common_30)
    first.commit_stream()
    second.commit_stream()
    # A committed stream holds a reservation. This is the rule, stated over the
    # Python model -- it cannot observe max9296.c, so it does not catch a release
    # placed on the common path in the driver. What catches that is the executed
    # case in max9296_exposure_failure_test.py that drives a successful
    # max9296_s_stream(sd, 1) and requires the release count to stay at zero.
    for camera, name in ((first, "first"), (second, "second")):
        if camera.fsync_contract_epoch != board.epoch:
            failures.append(f"a committed stream ({name}) holds no FSYNC reservation")
    if first.set_frame_interval(20) != "estale":
        failures.append("a streaming pair must refuse a shared cadence change")
    first.stop_stream()
    if second.set_frame_interval(20) != "estale":
        failures.append("a still-streaming peer must keep refusing a cadence change")
    second.stop_stream()
    if first.set_frame_interval(20) != "ok" or (first.fps, second.fps) != (20, 20):
        failures.append("a fully stopped pair must accept a new shared cadence")
    # The peer's rate was rewritten too, so its reported identity must stop
    # matching its own request -- the driver re-derives runtime from sensor->fps
    # on every sysfs read and compares raw fps, so it reports match=0 here.
    if second.prepare_status_matches():
        failures.append("a peer whose rate was rewritten must not report match=1")

    # An s_stream(0) that never had a start ends nothing, so it must leave the
    # reservation a successful prepare took. Stripping it there would let a peer
    # move the cadence out from under an instance whose hardware is already
    # initialized for the rate it prepared.
    board = Board()
    prepared, other = Camera(board), Camera(board)
    prepared.request_prepare(150, common_30)
    other.request_prepare(151, common_30)
    prepared.stop_stream()
    if prepared.fsync_contract_epoch != board.epoch:
        failures.append("a stop without a start released the prepared reservation")
    if other.set_frame_interval(20) != "estale":
        failures.append("a prepared instance must still refuse a conflicting cadence")

    # An explicit prepare 0 and an expired lease DO release the reservation now:
    # max9296_cancel_prepare() and max9296_prepare_lease_timeout() call the
    # release helper where they clear the lease, and max9296_remove()'s survivor
    # stop does the same when its disable reached the hardware (#88). Those legs
    # of #82 are closed, and the source check below pins the release rather than
    # its absence. One leg stays open on purpose: STREAMOFF keeps the
    # reservation when the disable write fails, because output that may still be
    # live must keep reserving its rate. What the
    # STREAMOFF release fixes is the streaming leg: keying it to the board-power
    # epoch left a rate bound for the life of the module, because that epoch does
    # not advance while any global power reference is held and the vendor capture
    # driver takes one and never gives it back.


    # What the released reservation then lets the next prepare do, asserted at
    # last (#84). The model used to compare hardware identity as an exact
    # fingerprint tuple including raw fps -- the pre-decoupling rule -- so it
    # rejected a switch the driver accepts, and pinning either answer would have
    # pinned the wrong one. It now compares what fps programs, as
    # max9296_fingerprint_equal() does.
    board = Board()
    switcher = Camera(board)
    switcher.prepare(fingerprint=(2560, 720, 30, 3))
    # The reservation has to be gone first -- max9296_configure_shared_fsync_
    # locked() refuses a different rate against the requester's OWN live
    # reservation, not just the peer's. Whether it is released by the paths #88
    # closes or by an epoch advance is not what this asserts; what follows is.
    switcher.drop_fsync_contract()
    if switcher.request_prepare(93, (2560, 720, 20, 3)) != "ready":
        failures.append("a cadence switch inside one hardware class must be accepted")
    if switcher.firmware_loads != 1:
        failures.append("a switch inside one hardware class must not reload firmware")

    # Each derived axis, isolated. At 640x360 the window edge and the exposure
    # safe max are the same number, so a pair that crosses both at once proves
    # neither: drop either axis from hardware_identity() and such a scenario
    # still refuses. These two hold one axis fixed while the other moves.
    board = Board()
    ceiling_only = Camera(board)
    ceiling_only.prepare(fingerprint=(640, 360, 60, 1))
    ceiling_only.drop_fsync_contract()
    if ceiling_only.request_prepare(95, (640, 360, 120, 1)) != "estale":
        failures.append("a switch moving only the preview ceiling must be refused")

    board = Board()
    route_only = Camera(board)
    route_only.prepare(fingerprint=(2560, 720, 30, 3))
    route_only.drop_fsync_contract()
    if route_only.request_prepare(96, (2560, 720, 40, 3)) != "estale":
        failures.append("a switch moving only the exposure seed cap class must be refused")

    # Across classes it is still refused: at 640x360 the 30 and 60 rates program
    # different preview ceilings, so they are different hardware.
    board = Board()
    crosser = Camera(board)
    crosser.prepare(fingerprint=(640, 360, 30, 1))
    crosser.drop_fsync_contract()
    if crosser.request_prepare(94, (640, 360, 60, 1)) != "estale":
        failures.append("a cadence switch across hardware classes must be refused")

    # GPIO1_IO01 is one active-low board reset owned only by max9296_0.  A cold
    # probe may assert it, but rebinding that owner while the peer keeps the
    # board powered must acquire the descriptor ASIS and preserve both the
    # physical value and the hardware epoch.
    board = Board()
    owner, peer = Camera(board), Camera(board)
    board.probe_reset_owner()
    if (
        board.reset_direction,
        board.reset_asserted,
        board.epoch,
        board.reset_direction_output_calls,
    ) != ("output", True, 0, 1):
        failures.append("cold reset-owner probe must safely assert reset without an epoch")
    peer.prepare(generation=100, fingerprint=common_30)
    peer_epoch = board.epoch
    owner_epoch = owner.initialized_epoch
    reset_state = (board.reset_direction, board.reset_asserted)
    board.unbind_reset_owner()
    if not board.reset_requested:
        failures.append("active owner unbind must retain the requested reset descriptor")
    board.probe_reset_owner()
    if (
        board.epoch != peer_epoch
        or (board.reset_direction, board.reset_asserted) != reset_state
        or not peer.hardware_current()
    ):
        failures.append("active reset-owner rebind must preserve reset, epoch, and peer hardware")
    if owner.initialized_epoch != owner_epoch:
        failures.append("reset-owner rebind must not fabricate a local hardware epoch")

    # The non-owner has no reset-gpios property, so its rebind is a physical
    # no-op.  Once the real last-off/first-on transition occurs, an ASIS-acquired
    # descriptor is explicitly made output and the epoch invalidates old
    # fingerprints before any later fast path.
    before_non_owner = (
        board.reset_direction,
        board.reset_asserted,
        board.epoch,
        board.reset_direction_output_calls,
    )
    board.probe_non_owner()
    if (
        board.reset_direction,
        board.reset_asserted,
        board.epoch,
        board.reset_direction_output_calls,
    ) != before_non_owner:
        failures.append("non-owner rebind must not touch the shared reset net")
    peer.begin_timeout()
    peer.finish_timeout()
    if board.users != 0 or not board.reset_asserted:
        failures.append("last-off must configure and assert an ASIS reset descriptor")
    direction_calls_after_off = board.reset_direction_output_calls
    board.get()
    if (
        board.reset_direction != "output"
        or board.reset_asserted
        or board.reset_direction_output_calls != direction_calls_after_off + 1
    ):
        failures.append("first-on must configure and toggle an ASIS reset descriptor")
    if peer.hardware_current():
        failures.append("a real shared reset must invalidate the peer hardware fast path")


def _same_block(text: str) -> bool:
    """Whether a release and the errno after it belong to the same failure branch.

    Measured as the net brace depth of the text between them. Zero is the plain
    form. Minus one is a braced guard body: the release sits one level deeper
    and the errno is back in the branch, which is the same branch. Plus one
    means the errno is inside a block the release is not -- the release was
    hoisted onto the path a successful start also takes, which is the defect
    this check exists for. Below minus one leaves the branch entirely.
    """
    depth = 0
    for char in text:
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth < -1:
                return False
    return depth in (0, -1)


_OWNERSHIP_GUARD = "if(bind_reserved)"


def _ownership_guarded(prefix: str, trailing: str = "") -> bool:
    """Whether `prefix` ends with the post-bind release's guard.

    Whitespace is squeezed and an opening brace tolerated, so a reflow or a
    braced body reads the same. The condition itself is not negotiable: a
    failed start gives back only the reservation the bind created for it.
    """
    squeezed = re.sub(r"\s+", "", prefix)
    if trailing:
        if not squeezed.endswith(trailing):
            return False
        squeezed = squeezed[: -len(trailing)]
    if squeezed.endswith("{"):
        squeezed = squeezed[:-1]
    return squeezed.endswith(_OWNERSHIP_GUARD)


def _statement_end(text: str, at: int) -> int:
    """Index of the `;` ending the statement that starts at `at`.

    Parentheses are balanced first, so a `;` inside the argument list -- a GNU
    statement expression, for instance -- is not mistaken for the terminator.
    """
    depth = 0
    for index in range(at, len(text)):
        char = text[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == ";" and depth <= 0:
            return index
    return -1


def function(source: str, name: str) -> str:
    start = -1
    for return_type in ("int", "void", "bool", "ssize_t", "u64"):
        for annotation in ("", "__maybe_unused "):
            start = source.find(f"static {return_type} {annotation}{name}(")
            if start >= 0:
                break
        if start >= 0:
            break
    if start < 0:
        return ""
    next_static = source.find("\nstatic ", start + 8)
    return source[start:] if next_static < 0 else source[start:next_static]


def code_only(source: str) -> str:
    """Remove comments and literals so register checks match executable code."""
    token = re.compile(
        r"/\*.*?\*/|//[^\n]*|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'",
        re.S,
    )
    return token.sub(lambda match: "\n" * match.group(0).count("\n"), source)


def check_source(source: str, failures: list[str]) -> None:
    code = code_only(source)
    required = (
        "enum max9296_prepare_request_state",
        "struct max9296_hw_fingerprint",
        "struct delayed_work prepare_lease_timeout",
        "bool prepare_lease_held",
        "bool hardware_valid",
        "u64 prepare_generation",
        "u64 initialized_epoch",
        "u64 stream_commit_epoch",
        "bool prepare_releasing",
        "max9296_prepare_hardware_locked",
        "max9296_prepare_matches_locked",
        "max9296_prepare_lease_timeout",
        "sysfs_prepare_show",
        "sysfs_prepare_store",
        "static DEVICE_ATTR(prepare, 0664",
        "max9296_hw_epoch",
    )
    for token in required:
        if token not in code:
            failures.append(f"missing prepare contract token: {token}")

    stream = function(code, "max9296_s_stream")
    # sensor->streaming is already read with READ_ONCE elsewhere, so annotating
    # its write side is an ordinary hardening, not a contract change. Normalize
    # it once, before any check anchors on the literal assignment.
    # Pad to the matched length: a shorter replacement would shift every later
    # offset, and the post-bind failure reports a max9296.c line derived from one.
    stream_at = code.find(stream)
    for pattern, plain in (
        (r"WRITE_ONCE\([ \t]*sensor->streaming[ \t]*,[ \t]*true[ \t]*\)",
         "sensor->streaming = true"),
        (r"WRITE_ONCE\([ \t]*sensor->streaming[ \t]*,[ \t]*false[ \t]*\)",
         "sensor->streaming = false"),
        (r"READ_ONCE\([ \t]*sensor->streaming[ \t]*\)", "sensor->streaming"),
    ):
        stream = re.sub(
            pattern, lambda m, plain=plain: plain.ljust(len(m.group(0))), stream
        )
    show = function(code, "sysfs_prepare_show")
    store = function(code, "sysfs_prepare_store")
    parser = function(code, "max9296_parse_prepare_command")
    cancel_prepare = function(code, "max9296_cancel_prepare")
    power = function(code, "max9296_s_power")
    timeout = function(code, "max9296_prepare_lease_timeout")
    remove = function(code, "max9296_remove")
    loadfw = function(code, "max9296_loadfw")
    request_locked = function(code, "max9296_prepare_request_locked")
    request = function(code, "max9296_prepare_request")
    fsync_contract = function(code, "max9296_configure_shared_fsync_locked")
    can_arm = function(code, "max9296_prepare_lease_can_arm_locked")
    epoch_gate = function(code, "max9296_stream_epoch_current")
    fsync_pulse = function(code, "max9296_fsync_pulse_current")
    output_gate = function(code, "max9296_enable_output_locked")
    output_disable = function(code, "max9296_disable_stream_mipi")
    set_fmt = function(code, "max9296_set_fmt")
    set_interval = function(code, "max9296_s_frame_interval")
    enable_store = function(code, "sysfs_enable_store")
    probe = function(code, "max9296_probe")
    acquire_reset = function(code, "max9296_acquire_reset_gpio")
    release_reset = function(code, "max9296_release_board_reset_gpio")
    put_orphaned_reset = function(code, "max9296_put_orphaned_reset_gpio_locked")
    prepare_reset = function(code, "max9296_prepare_reset_gpio_locked")
    reset = function(code, "max9296_reset")
    set_power_on = function(code, "max9296_set_power_on")
    set_power_off = function(code, "max9296_set_power_off")
    board_power = function(code, "max9296_set_power")
    prepare_hw_start = code.find("static int max9296_prepare_hardware_locked(")
    prepare_hw = (
        function(code[prepare_hw_start:], "max9296_prepare_hardware_locked")
        if prepare_hw_start >= 0
        else ""
    )

    request_scaffolding = (
        "MAX9296_PREP_IDLE",
        "MAX9296_PREP_PREPARING",
        "MAX9296_PREP_READY",
        "MAX9296_PREP_STALE",
        "MAX9296_PREP_CONSUMED",
        "MAX9296_PREP_FAILED",
        "MAX9296_PREP_EXPIRED",
        "prepare_state",
        "prepare_lease_generation",
        "prepare_errno",
        "bool dying",
        "bool prepare_releasing",
    )
    for token in request_scaffolding:
        if token not in source:
            failures.append(f"missing Task 3 request scaffolding: {token}")

    truthful_prepare_order = (
        "max9296_preflight_prepare_locked",
        "max9296_set_mode",
        "max9296_loadfw",
        "max9296_post_firmware_program_locked",
        "max9296_apply_cached_crop",
        "max9296_apply_cached_controls",
        "initialized_fingerprint",
        "hardware_valid = true",
    )
    truthful_positions = [prepare_hw.find(token) for token in truthful_prepare_order]
    if any(position < 0 for position in truthful_positions) or (
        truthful_positions != sorted(truthful_positions)
    ):
        failures.append("hardware prepare does not preflight/replay before publication")

    for token in (
        "max9296_set_power(sensor, true)",
        "max9296_prepare_hardware_locked",
        "prepare_lease_held = true",
        "MAX9296_PREP_READY",
    ):
        if token not in request_locked:
            failures.append(f"prepare request ownership transition missing: {token}")

    # The vendor capture driver leaks s_power(1) references, so power_count is
    # not evidence of a live owner.  Only real streaming may reject a prepare.
    if "sensor->power_count > 0 || sensor->streaming" in request:
        failures.append(
            "prepare must not reject an idle instance solely for a leaked power reference"
        )
    if "sensor->streaming" not in request:
        failures.append("prepare must still reject a streaming owner")
    if "max9296_prepare_adopt_power_locked" not in request_locked:
        failures.append("prepare must adopt a leaked power reference instead of duplicating it")
    adopt = function(code, "max9296_prepare_adopt_power_locked")
    for token in ("sensor->power_count", "lockdep_assert_held"):
        if token not in adopt:
            failures.append(f"power adoption helper missing: {token}")

    if "mod_delayed_work" in code:
        failures.append("mutable delayed work must not be requeued with mod_delayed_work")

    request_lock = request.find("mutex_trylock(&sensor->prepare_request_lock)")
    cancel = request.find("cancel_delayed_work_sync(&sensor->prepare_lease_timeout)")
    lock = request.find("mutex_lock(&sensor->lock)")
    preflight = request.find("max9296_preflight_prepare_locked")
    contract = request.find("max9296_update_shared_fsync_locked")
    apply = request.find("max9296_apply_prepare_fingerprint_locked")
    prepared = request.find("max9296_prepare_request_locked")
    renewal_generation = request.find("sensor->prepare_generation = generation")
    renewal_lease_generation = request.find(
        "sensor->prepare_lease_generation = generation", renewal_generation
    )
    renewal_arm = request.find("max9296_queue_prepare_lease_locked", renewal_generation)
    fresh_arm = request.find("queue_delayed_work", prepared)
    unlock = request.rfind("mutex_unlock(&sensor->lock)")
    request_unlock = request.rfind("mutex_unlock(&sensor->prepare_request_lock)")
    if not (
        0 <= request_lock < cancel < lock < preflight < contract < apply < prepared < fresh_arm
        < unlock < request_unlock
    ):
        failures.append(
            "actual prepare path must drain, preflight before shared FPS mutation, "
            "prepare, arm, then release request admission"
        )
    if not (
        0 <= contract < renewal_generation < renewal_lease_generation < renewal_arm
    ):
        failures.append("actual renewal path does not publish generation before rearm")
    if "60 * HZ" not in request:
        failures.append("actual prepare path does not arm the 60-second lease timeout")
    if "max9296_rearm_prepare_lease" in code:
        failures.append("dead prepare renewal helper remains in production")

    fresh_config_lock = request_locked.find(
        "mutex_lock(&max9296_fsync_config_lock)"
    )
    fresh_preflight = request_locked.find("max9296_preflight_prepare_locked")
    fresh_power = request_locked.find("max9296_set_power(sensor, true)")
    fresh_contract = request_locked.find(
        "max9296_configure_shared_fsync_locked"
    )
    fresh_apply = request_locked.find("max9296_apply_prepare_fingerprint_locked")
    fresh_request_write = request_locked.find(
        "sensor->prepare_generation = generation"
    )
    if not (
        0 <= fresh_preflight < fresh_config_lock < fresh_power < fresh_contract < fresh_apply
        < fresh_request_write
    ):
        failures.append(
            "fresh prepare does not preflight then atomically acquire power/reserve FPS before "
            "publishing live/request state"
        )

    for token in (
        "mutex_lock(&max9296_power_lock)",
        "mutex_lock(&max9296_shared_lock)",
        "fsync_contract_epoch",
        "fsync_contract_fps",
        "peer->fsync_contract_epoch",
        "peer->fsync_contract_fps",
        "WRITE_ONCE(peer->fps, fps)",
        "-ESTALE",
    ):
        if token not in fsync_contract:
            failures.append(f"shared-FSYNC contract missing: {token}")
    if "mutex_lock(&peer->lock)" in fsync_contract:
        failures.append("shared-FSYNC contract introduces cross-instance sensor-lock ABBA")

    fsync_power_lock = fsync_contract.find("mutex_lock(&max9296_power_lock)")
    fsync_dying = fsync_contract.find("READ_ONCE(sensor->dying)", fsync_power_lock)
    fsync_shared_lock = fsync_contract.find(
        "mutex_lock(&max9296_shared_lock)", fsync_dying
    )
    fsync_peer = fsync_contract.find(
        "max9296_ready_shared_peer_locked(sensor)", fsync_shared_lock
    )
    fsync_self_check = fsync_contract.find(
        "sensor->fsync_contract_epoch == epoch", fsync_peer
    )
    fsync_peer_check = fsync_contract.find(
        "peer->fsync_contract_epoch == epoch", fsync_self_check
    )
    fsync_reject = fsync_contract.find("ret = -ESTALE", fsync_peer_check)
    fsync_bind = fsync_contract.find("if (bind)", fsync_reject)
    fsync_self_write = fsync_contract.find(
        "sensor->fsync_contract_epoch = epoch", fsync_bind
    )
    fsync_live_write = fsync_contract.find("WRITE_ONCE(sensor->fps, fps)")
    fsync_peer_write = fsync_contract.find("WRITE_ONCE(peer->fps, fps)")
    fsync_shared_unlock = fsync_contract.find(
        "mutex_unlock(&max9296_shared_lock)", fsync_peer_write
    )
    fsync_power_unlock = fsync_contract.find(
        "mutex_unlock(&max9296_power_lock)", fsync_shared_unlock
    )
    if not (
        0 <= fsync_power_lock < fsync_dying < fsync_shared_lock < fsync_peer
        < fsync_self_check < fsync_peer_check < fsync_reject < fsync_bind
        < fsync_self_write < fsync_live_write < fsync_peer_write
        < fsync_shared_unlock < fsync_power_unlock
    ):
        failures.append(
            "shared-FSYNC helper must snapshot epoch/peer, reject mismatches, "
            "then publish cadence under power/shared locks"
        )
    pre_reject = fsync_contract[:fsync_reject]
    for mutation in (
        r"sensor->fsync_contract_epoch\s*=\s*epoch",
        r"sensor->fsync_contract_fps\s*=\s*fps",
        r"WRITE_ONCE\(sensor->fps",
        r"WRITE_ONCE\(peer->fps",
        r"sensor->prepare_(?:state|generation|fingerprint)\s*=",
    ):
        if re.search(mutation, pre_reject):
            failures.append(
                "shared-FSYNC mismatch path mutates live/request state before rejection"
            )
            break

    contract_call = request.find("max9296_update_shared_fsync_locked")
    first_live_write = min(
        position
        for position in (
            request.find("sensor->prepare_generation = generation"),
            request.find("max9296_apply_prepare_fingerprint_locked"),
        )
        if position >= 0
    )
    if not (0 <= contract_call < first_live_write):
        failures.append("shared-FSYNC mismatch can mutate request/live state before rejection")

    for token in (
        "prepare_lease_held",
        "power_count == 0",
        "MAX9296_PREP_READY",
        "MAX9296_PREP_STALE",
        "prepare_generation",
        "prepare_lease_generation",
        "sensor->dying",
    ):
        if token not in can_arm:
            failures.append(f"post-drain lease revalidation missing: {token}")

    for token in (
        "INIT_DELAYED_WORK(&sensor->prepare_lease_timeout",
        "MAX9296_PREP_IDLE",
    ):
        if token not in probe:
            failures.append(f"probe lease initialization missing: {token}")

    if "max9296_prepare_hardware_locked" not in stream:
        failures.append("legacy s_stream does not use the common prepare helper")
    if "max9296_prepare_matches_locked" not in stream:
        failures.append("s_stream has no prepared fingerprint fast path")
    for token in ("initialized_epoch", "max9296_hw_epoch", "-ESTALE"):
        if token not in stream:
            failures.append(f"s_stream decision table missing: {token}")
    if "max9296_prepare_request" not in store:
        failures.append("sysfs prepare does not use the common prepare helper")
    stream_normalize = stream.find("max9296_normalize_fingerprint_locked")
    stream_preflight = stream.find(
        "max9296_preflight_prepare_locked", stream_normalize
    )
    stream_contract = stream.find(
        "max9296_update_shared_fsync_locked", stream_preflight
    )
    stream_epoch = stream.find("epoch = READ_ONCE(max9296_hw_epoch)", stream_contract)
    stream_hardware = stream.find("max9296_prepare_hardware_locked", stream_epoch)
    if not (
        0 <= stream_normalize < stream_preflight < stream_contract < stream_epoch < stream_hardware
        # The requested rate and reserve=true must reach the bind; their textual
        # adjacency is not the point, so a wrapper around the argument is fine.
        and re.search(
            r"fingerprint\.fps\)?\s*,\s*true", stream[stream_contract:stream_epoch]
        )
    ):
        failures.append(
            "STREAMON must preflight before binding shared FPS or programming hardware"
        )

    for token in (
        "kmemdup_nul",
        "memchr",
        "strsep",
        "kstrtoull",
        "generation == 0",
        "fps < 1",
        "command->fps > MAX9296_FPS_HARD_MAX",
        "MAX9296_MODE_2560x720",
        "MAX9296_MODE_1280x720",
        "MAX9296_MODE_3840x1080",
        "MAX9296_MODE_1920x1080",
        "-EINVAL",
    ):
        if token not in parser:
            failures.append(f"strict prepare parser/tuple validation missing: {token}")

    if "max_fps" in parser:
        failures.append(
            "prepare parser must not reject on the mode max_fps (#122: warn only)"
        )

    fingerprint_struct = source[source.find("struct max9296_hw_fingerprint") :]
    fingerprint_struct = fingerprint_struct[: fingerprint_struct.find("};") + 2]
    if "bool crop_enable;" not in fingerprint_struct:
        failures.append("prepare hardware identity omits crop_enable")
    normalize_start = code.rfind("static int max9296_normalize_fingerprint_locked(")
    normalize = (
        function(code[normalize_start:], "max9296_normalize_fingerprint_locked")
        if normalize_start >= 0
        else ""
    )
    if "fingerprint->crop_enable = sensor->ctrl_cache.crop_enable" not in normalize:
        failures.append("runtime prepare identity omits cached crop_enable")
    fingerprint_equal_start = code.rfind("static bool max9296_fingerprint_equal(")
    fingerprint_equal = (
        function(code[fingerprint_equal_start:], "max9296_fingerprint_equal")
        if fingerprint_equal_start >= 0
        else ""
    )
    if "left->crop_enable == right->crop_enable" not in fingerprint_equal:
        failures.append("prepare matching ignores crop_enable")
    numeric_parse = re.search(
        r"ret\s*=\s*kstrtoull\([^;]+;\s*if\s*\(ret\)\s*\{\s*"
        r"ret\s*=\s*-EINVAL;\s*goto\s+out;\s*\}",
        parser,
        re.S,
    )
    if not numeric_parse:
        failures.append("prepare numeric overflow/syntax errno is not normalized to EINVAL")
    if "MEDIA_BUS_FMT_UYVY8_2X8" not in store:
        failures.append("prepare command must derive the sole UYVY media-bus code")

    if not re.search(
        r"prepare_lease_held\s*=\s*false.*power_count\+\+", power, re.S
    ):
        failures.append("s_power has no atomic lease-to-local-owner transfer")
    if "prepare_state != MAX9296_PREP_STALE" not in power:
        failures.append("s_power lease transfer erases a changed prepared tuple")
    if "WARN_ON(sensor->power_count <= 0)" not in power:
        failures.append("s_power does not reject local power-count underflow")
    if "sensor->dying" not in power or "-ENODEV" not in power:
        failures.append("s_power remains open after remove admission is withdrawn")

    if "MAX9296_PREP_PREPARING" in timeout:
        failures.append("lease timeout must never abort PREPARING hardware I/O")
    if "max9296_set_power(sensor, false)" not in timeout:
        failures.append("lease timeout does not return the board-global user")
    for token in (
        "max9296_prepare_lease_can_arm_locked",
        "prepare_lease_generation",
        "prepare_lease_held = false",
        "MAX9296_PREP_EXPIRED",
        "prepare_releasing",
    ):
        if token not in timeout:
            failures.append(f"lease timeout recheck missing: {token}")

    if "cancel_delayed_work_sync(&sensor->prepare_lease_timeout)" not in remove:
        failures.append("remove does not synchronously drain lease expiry")
    else:
        cancel = remove.find(
            "cancel_delayed_work_sync(&sensor->prepare_lease_timeout)"
        )
        before = remove[:cancel]
        if before.rfind("mutex_lock(&sensor->lock)") > before.rfind(
            "mutex_unlock(&sensor->lock)"
        ):
            failures.append("remove sync-cancels timeout while holding sensor lock")

    for token in (
        "WRITE_ONCE(sensor->dying, true)",
        "WRITE_ONCE(sensor->shared.probe_ready, false)",
        "prepare_lease_held",
        "power_count > 0",
        "max9296_power_users--",
        "max9296_hw_epoch++",
    ):
        if token not in remove:
            failures.append(f"remove lease reconciliation missing: {token}")

    remove_serial_lock = remove.find("mutex_lock(&max9296_remove_lock)")
    remove_peer_lookup = remove.find(
        "peer = max9296_declared_shared_peer_locked(sensor)"
    )
    remove_peer_use = remove.find("peer->shared.sensor", remove_peer_lookup)
    remove_clientdata_clear = remove.find("i2c_set_clientdata(client, NULL)")
    remove_serial_unlock = remove.rfind("mutex_unlock(&max9296_remove_lock)")
    if not (
        "static DEFINE_MUTEX(max9296_remove_lock)" in code
        and 0 <= remove_serial_lock < remove_peer_lookup < remove_peer_use
        < remove_clientdata_clear < remove_serial_unlock
    ):
        failures.append(
            "remove must serialize declared-peer detach through clientdata withdrawal"
        )

    fresh_arm_check = request.find(
        "if (!max9296_prepare_lease_can_arm_locked(sensor, generation)"
    )
    fresh_arm_exit = request.find("goto unlock", fresh_arm_check)
    if not (
        0 <= fresh_arm_check < fresh_arm_exit
        and "goto release_unarmed_lease" in request[fresh_arm_check:fresh_arm_exit]
    ):
        failures.append("fresh prepare arm failure bypasses common lease cleanup")
    unarmed_cleanup = request[request.find("release_unarmed_lease:"):]
    unarmed_drop = unarmed_cleanup.find("max9296_drop_fsync_contract_locked")
    unarmed_lease_clear = unarmed_cleanup.find("prepare_lease_held = false")
    unarmed_power_put = unarmed_cleanup.find("max9296_set_power(sensor, false)")
    if not (0 <= unarmed_drop < unarmed_lease_clear < unarmed_power_put):
        failures.append(
            "unarmed prepare must drop its FSYNC reservation before ownership"
        )

    for attr_lifecycle in (
        "device_create_file(&client->dev, &dev_attr_prepare)",
        "device_remove_file(&client->dev, &dev_attr_prepare)",
    ):
        if attr_lifecycle not in source:
            failures.append(f"prepare sysfs lifecycle missing: {attr_lifecycle}")

    for callback_name, callback in (("show", show), ("store", store)):
        for admission in (
            "READ_ONCE(sensor->shared.probe_ready)",
            "sensor->dying",
            "-EAGAIN",
            "-ENODEV",
        ):
            if admission not in callback:
                failures.append(
                    f"prepare {callback_name} callback admission missing: {admission}"
                )

    cancel_request_lock = cancel_prepare.find(
        "mutex_trylock(&sensor->prepare_request_lock)"
    )
    cancel_sync = cancel_prepare.find(
        "cancel_delayed_work_sync(&sensor->prepare_lease_timeout)"
    )
    cancel_sensor_lock = cancel_prepare.find("mutex_lock(&sensor->lock)")
    cancel_release = cancel_prepare.find("max9296_set_power(sensor, false)")
    if not (
        0 <= cancel_request_lock < cancel_sync < cancel_sensor_lock < cancel_release
    ):
        failures.append("prepare=0 must sync-drain outside sensor lock before release")
    for token in (
        "sensor->streaming",
        "sensor->power_count > 0",
        "prepare_lease_held",
        "prepare_lease_held = false",
        "-EBUSY",
    ):
        if token not in cancel_prepare:
            failures.append(f"prepare=0 ownership guard missing: {token}")

    for name, body in (
        ("ACTIVE format", set_fmt),
        ("ACTIVE fps", set_interval),
        ("enable", enable_store),
    ):
        if "max9296_mark_prepare_stale_locked" not in body:
            failures.append(f"{name} rewrite cannot mark a changed request stale")
    interval_contract = set_interval.find("max9296_update_shared_fsync_locked")
    interval_stale = set_interval.find("max9296_mark_prepare_stale_locked")
    if not (0 <= interval_contract < interval_stale):
        failures.append("V4L2 FPS path does not reject shared mismatch before mutation")
    for token in ("WRITE_ONCE(peer->fps, fps)", "WRITE_ONCE(peer->frame_interval"):
        if token not in fsync_contract:
            failures.append(f"legacy shared-FPS propagation missing: {token}")
    if set_fmt.find("V4L2_SUBDEV_FORMAT_TRY") > set_fmt.find(
        "max9296_mark_prepare_stale_locked"
    ):
        failures.append("TRY format can reach prepare invalidation")
    enable_lock = enable_store.find("mutex_lock(&sensor->lock)")
    enable_write = enable_store.find("sensor->enable =")
    enable_unlock = enable_store.find("mutex_unlock(&sensor->lock)")
    if not (0 <= enable_lock < enable_write < enable_unlock):
        failures.append("enable sysfs mutation is not protected by sensor->lock")

    admission_start = stream.find("if (enable) {")
    request_trylock = stream.find("mutex_trylock(&sensor->prepare_request_lock)")
    trylock = stream.find("mutex_trylock(&sensor->lock)")
    if not (0 <= admission_start < request_trylock < trylock) or "mutex_lock(&sensor->lock)" in stream[admission_start:trylock]:
        failures.append("STREAMON can wait through a long PREPARING/releasing owner")
    for token in (
        "READ_ONCE(sensor->dying)",
        "READ_ONCE(sensor->prepare_state) == MAX9296_PREP_PREPARING",
        "READ_ONCE(sensor->prepare_releasing)",
        "mutex_trylock(&sensor->prepare_request_lock)",
        "mutex_trylock(&sensor->lock)",
        "-ENODEV",
        "-EBUSY",
    ):
        if token not in stream:
            failures.append(f"s_stream nonblocking admission missing: {token}")
    action = stream.find("max9296_normalize_fingerprint_locked")
    locked_dying = stream.find("sensor->dying", trylock)
    locked_preparing = stream.find(
        "sensor->prepare_state == MAX9296_PREP_PREPARING", trylock
    )
    locked_releasing = stream.find("sensor->prepare_releasing", trylock)
    if not (
        0 <= trylock < locked_dying < action
        and trylock < locked_preparing < action
        and trylock < locked_releasing < action
    ):
        failures.append("s_stream does not revalidate admission after acquiring the lock")
    final_power_lock = stream.find("mutex_lock(&max9296_power_lock)", action)
    final_dying = stream.find("READ_ONCE(sensor->dying)", final_power_lock)
    final_commit = stream.find("max9296_stream_commit_locked(sensor)")
    final_streaming = stream.find("sensor->streaming = true", final_commit)
    final_power_unlock = stream.find("mutex_unlock(&max9296_power_lock)", final_commit)
    if not (
        0 <= final_power_lock < final_dying < final_commit < final_streaming
        < final_power_unlock
    ):
        failures.append("final STREAMON revalidation and commit are not removal-atomic")
    sensor_unlock = stream.rfind("mutex_unlock(&sensor->lock)")
    request_unlock = stream.rfind("mutex_unlock(&sensor->prepare_request_lock)")
    if not (0 <= sensor_unlock < request_unlock):
        failures.append("STREAMON releases its request admission gate too early")

    fsync = function(code, "max9296_fsync")
    enable = function(code, "max9296_enable")
    for gate in (
        "sensor->streaming",
        "hardware_valid",
        "initialized_epoch",
        "stream_commit_epoch",
        "max9296_hw_epoch",
    ):
        if gate not in epoch_gate:
            failures.append(f"epoch stream predicate missing: {gate}")
    for name, body in (("fsync", fsync), ("enable", enable)):
        if "max9296_stream_epoch_current" not in body:
            failures.append(f"{name} lacks current-epoch stream gate")
    if (
        "READ_ONCE(sensor->fps)" not in fsync
        or "READ_ONCE(sensor->shared.sensor->fps)" not in fsync
    ):
        failures.append(
            "physical shared-FSYNC cadence does not consume the synchronized FPS"
        )

    actual_pulses = re.findall(
        r"gpiod_set_value_cansleep\s*\([^;]*fsync_gpio[^;]*;", code, re.S
    )
    helper_pulses = re.findall(
        r"gpiod_set_value_cansleep\s*\([^;]*fsync_gpio[^;]*;", fsync_pulse, re.S
    )
    if len(actual_pulses) != 2 or actual_pulses != helper_pulses:
        failures.append("every actual FSYNC edge must be centralized in the final gate")
    pulse_values = []
    for pulse in helper_pulses:
        match = re.search(r",\s*([01])\s*\)\s*;\s*$", pulse)
        pulse_values.append(int(match.group(1)) if match else None)
    if pulse_values != [1, 0]:
        failures.append("FSYNC final gate must emit exactly one high then one low edge")
    power_lock = fsync_pulse.find("mutex_lock(&max9296_power_lock)")
    primary_gate = fsync_pulse.find("max9296_stream_epoch_current(primary)")
    secondary_gate = fsync_pulse.find("max9296_stream_epoch_current(secondary)")
    owner_dying_gate = fsync_pulse.find("READ_ONCE(gpio_owner->dying)")
    dying_gate = fsync_pulse.find("READ_ONCE(primary->dying)")
    first_pulse = fsync_pulse.find("gpiod_set_value_cansleep")
    last_pulse = fsync_pulse.rfind("gpiod_set_value_cansleep")
    power_unlock = fsync_pulse.find("mutex_unlock(&max9296_power_lock)")
    if not (
        0 <= power_lock < owner_dying_gate < dying_gate < primary_gate < first_pulse
        and power_lock < secondary_gate < first_pulse
        and first_pulse < last_pulse < power_unlock
    ):
        failures.append("FSYNC final predicates and full pulse are not epoch-atomic")
    if fsync.count("max9296_fsync_pulse_current") != 4:
        failures.append(
            "each single, dual, local-only, and peer-only FSYNC branch needs the final helper"
        )
    if not re.search(
        r"max9296_fsync_pulse_current\s*\(\s*sensor\s*,\s*"
        r"sensor->shared\.sensor\s*,\s*NULL\s*,",
        fsync,
        re.S,
    ):
        failures.append("peer-only FSYNC must keep the local GPIO owner separate")

    # #111: RUNNING is published by the final gate itself, inside the locked
    # pulse and only for the streams that authorized it.  A store after the
    # unlock and the low-phase sleep overwrote a STREAMOFF's IDLE.
    running_stores = {
        match.group(1): match.start()
        for match in re.finditer(
            r"\b(\w+)->state\.fsync\s*=\s*MAX9296_STATE_RUNNING\s*;", fsync_pulse
        )
    }
    if set(running_stores) != {"primary", "secondary"} or not all(
        last_pulse < position < power_unlock for position in running_stores.values()
    ):
        failures.append("FSYNC RUNNING must be published inside the final gate's locked pulse")
    if re.search(r"state\.fsync\s*=(?!=)", fsync) or re.search(
        r"[;{}]\s*\*\s*fsync_state\s*=(?!=)", fsync
    ):
        failures.append("the FSYNC thread must not store state.fsync outside the final gate")
    if re.search(r"shared\.sensor->state\.fsync\s*=(?!=)", stream):
        failures.append("STREAMOFF must not clear a still-streaming peer's FSYNC state")
    if re.search(r"(->|\.)restart\b", code):
        failures.append("the GPIO-owner-only FSYNC restart hold must not come back")

    output_write_pattern = re.compile(
        r"maxim_ops_i2c_write\s*\([^;]*\b0x0313\b\s*,\s*"
        r"(?P<value>0x[0-9a-fA-F]+)\b[^;]*;",
        re.S,
    )
    all_output_writes = list(output_write_pattern.finditer(code))
    nonzero_output_writes = [
        match.group(0)
        for match in all_output_writes
        if int(match.group("value"), 16) != 0
    ]
    zero_output_writes = [
        match.group(0)
        for match in all_output_writes
        if int(match.group("value"), 16) == 0
    ]
    helper_output_writes = [
        match.group(0) for match in output_write_pattern.finditer(output_gate)
    ]
    disable_output_writes = [
        match.group(0) for match in output_write_pattern.finditer(output_disable)
    ]
    if (
        len(all_output_writes) != 3
        or nonzero_output_writes != helper_output_writes
        or zero_output_writes != disable_output_writes
        or len(helper_output_writes) != 2
        or len(disable_output_writes) != 1
    ):
        failures.append(
            "all executable DES 0x0313 writes must be either gated nonzero "
            "enables or the sole stream-off disable"
        )
    table_output_pattern = re.compile(
        r"\{\s*0x00\s*,\s*0x0313\s*,\s*\d+\s*,\s*"
        r"(?P<value>0x[0-9a-fA-F]+)\s*,\s*\d+\s*,\s*\d+\s*\}"
    )
    table_output_writes = list(table_output_pattern.finditer(code))
    if len(table_output_writes) != 3 or any(
        int(match.group("value"), 16) != 0 for match in table_output_writes
    ):
        failures.append("every 0x0313 register-table entry must remain output-disabled")
    if code.count("0x0313") != len(all_output_writes) + len(table_output_writes):
        failures.append("an executable 0x0313 occurrence escaped structural classification")
    held_assert = output_gate.find("lockdep_assert_held(&sensor->lock)")
    output_power_lock = output_gate.find("mutex_lock(&max9296_power_lock)")
    output_dying = output_gate.find("sensor->dying")
    output_epoch = output_gate.find("max9296_stream_epoch_current(sensor)")
    first_output = output_gate.find("0x0313")
    last_output = output_gate.rfind("0x0313")
    output_power_unlock = output_gate.find("mutex_unlock(&max9296_power_lock)")
    if not (
        0 <= held_assert < output_power_lock < output_dying < output_epoch < first_output
        and first_output < last_output < output_power_unlock
    ):
        failures.append("DES writes lack the sensor-locked, epoch-atomic final gate")
    enable_lock = enable.find("mutex_lock(&sensor->lock)")
    output_call = enable.find("max9296_enable_output_locked(sensor)")
    enable_unlock = enable.find("mutex_unlock(&sensor->lock)", output_call)
    if not (0 <= enable_lock < output_call < enable_unlock):
        failures.append("DES output helper is not called while holding sensor->lock")
    disable_power_lock = stream.find("mutex_lock(&max9296_power_lock)", final_power_unlock)
    streaming_false = stream.find("sensor->streaming = false", disable_power_lock)
    disable_call = stream.find("max9296_disable_stream_mipi(sensor)", streaming_false)
    disable_power_unlock = stream.find(
        "mutex_unlock(&max9296_power_lock)", disable_call
    )
    if not (
        0 <= disable_power_lock < streaming_false < disable_call
        < disable_power_unlock
    ):
        failures.append("STREAMOFF publication and output disable are not pulse-atomic")

    # The FSYNC reservation lives for as long as this instance needs the pulse
    # train, not for the life of the hardware epoch -- the epoch does not advance
    # while the vendor capture driver holds its power reference, which left a
    # rate bound until the module was unbound.  Releasing it on STREAMOFF has to
    # happen after the power lock is dropped, because the helper takes the
    # fsync-config lock and then the power lock itself.
    # Search from the start of the STREAMOFF branch, not from the power-lock
    # release: str.find(needle, start) never returns an index below start, so
    # searching from the release would make the ordering test vacuous -- every
    # hit would satisfy it and a call placed inside the power-lock region would
    # be reported as missing instead. Three source states must give three
    # verdicts: absent, inside the region, and after it.
    disable_branch = stream.rfind("} else {", 0, disable_power_lock)
    disable_drop = stream.find(
        "max9296_drop_fsync_contract_locked(sensor)", disable_branch
    )
    if disable_branch < 0:
        failures.append("STREAMOFF branch is not locatable")
    elif disable_drop < 0:
        failures.append("STREAMOFF does not release the FSYNC reservation")
    elif disable_power_lock < disable_drop < disable_power_unlock:
        failures.append(
            "STREAMOFF releases the FSYNC reservation under the power lock"
        )
    elif disable_drop < disable_power_lock:
        failures.append(
            "STREAMOFF releases the FSYNC reservation before disabling output"
        )
    else:
        # And only when this call ended a stream. An s_stream(0) arriving without
        # a start ends nothing, so releasing there would take the reservation from
        # an instance holding a prepared, initialized rate. The flag has to be
        # captured under the power lock, before sensor->streaming is cleared,
        # which is why the check looks for it between the lock and the release.
        captured = stream.find("was_streaming = sensor->streaming", disable_power_lock)
        cleared = stream.find("sensor->streaming = false", disable_power_lock)
        if not (0 <= captured < disable_power_unlock):
            failures.append(
                "STREAMOFF does not capture whether it ended a stream under the power lock"
            )
        elif not (0 <= captured < cleared):
            # Capturing after the clear would read false every time, so the
            # release would never fire and the guard would silently disable it.
            failures.append(
                "STREAMOFF captures whether it ended a stream after clearing it"
            )
        # What the guard must MEAN -- release exactly when this call ended a
        # stream and the output went off -- is not expressible as a substring
        # test: reordering the guard and the release, detaching them, spelling
        # `!ret` as `ret == 0`, or hiding a matching shape in a dead branch all
        # satisfy any such test while changing the behaviour, and each of those
        # states was demonstrated against an earlier revision of this check.
        # max9296_exposure_failure_test.py links the real function and counts
        # the releases, which answers it directly. What stays here is what
        # executing the function cannot see: where the call sits relative to the
        # power lock, and which branch it belongs to.


    # A failed start must not take the reservation away from an instance that is
    # still streaming, because sensor->streaming is written only after the
    # cached replay succeeds and the kthread keeps pulsing for it meanwhile.
    # The helper's polarity is checked by executing it, not by matching its text
    # (see max9296_exposure_failure_test.py). All that is asserted here is that
    # the field still takes part at all -- a helper that stopped consulting
    # sensor->streaming would be a different contract, not a reformat.
    idle_guard = function(code, "max9296_drop_fsync_contract_if_idle_locked")
    if not idle_guard:
        failures.append("the failed-start release helper is no longer locatable")
    elif "sensor->streaming" not in idle_guard:
        failures.append("the failed-start release does not exempt a streaming instance")

    # Each release belongs inside the failure branch it unwinds, not on the path a
    # successful start also takes -- a release on the common path would leave every
    # committed stream without a reservation. Require the release and the errno
    # assignment to sit in the same block: no brace may separate them.
    bind_at = stream.find("max9296_update_shared_fsync_locked(")
    if bind_at < 0:
        failures.append("STREAMON no longer binds the shared cadence")
        bind_at = 0
    for token, label in (
        ("ret = -ESTALE;", "the identity-mismatch exit"),
        ("ret = -ENODEV;", "the dying exit"),
    ):
        # Search past the bind: the same errno is also returned before it, and
        # matching that one would judge the wrong branch.
        at = stream.find(token, bind_at)
        if at < 0:
            failures.append(f"STREAMON no longer has {label}")
            continue
        release = stream.rfind("drop_fsync_contract", bind_at, at)
        if release < 0:
            failures.append(f"{label} does not release the FSYNC reservation")
        elif not _same_block(stream[release:at]):
            failures.append(f"{label} releases outside its own failure branch")
        elif not _ownership_guarded(stream[:release], "max9296_"):
            # A failed start gives back only what it reserved. The bind succeeds
            # when the requested rate equals one already reserved, rewriting the
            # same two fields, so an unconditional release here would take a
            # prepare lease's cadence -- the state the model forbids for the
            # STREAMOFF direction.
            failures.append(f"{label} releases a reservation the bind did not take")



    # Cancel, lease expiry and the remove-time survivor stop each end the thing
    # that held the reservation, so each gives it back at that point (#88).
    # Before that, all three left it bound in a live epoch and the shared-FSYNC
    # conflict check kept rejecting the peer's other rate with ESTALE, with
    # cleanup depending on some later call happening to sweep it.
    # Require the helper, not a spelling of the fields: zeroing fsync_contract_*
    # in place would release too, but skips the fsync-config -> power lock order
    # the helper exists to take. The unguarded name is the right one here --
    # _if_idle_locked is the failed-STREAMON variant and does not contain this
    # substring, so it cannot satisfy the check by accident.
    for name in (
        "max9296_cancel_prepare",
        "max9296_prepare_lease_timeout",
        "max9296_remove",
    ):
        body = function(code, name)
        if not body:
            # function() returns "" for a name it cannot find, which would make
            # this loop pass vacuously after a rename or a return-type change.
            failures.append(f"{name} is no longer locatable")
            continue
        if "max9296_drop_fsync_contract_locked" not in body:
            failures.append(f"{name} leaves an orphaned FSYNC reservation")

    # remove is the one of the three that stops a live stream, so its release
    # carries STREAMOFF's rule: only a stop that reached the hardware releases,
    # because a failed disable may still be driving FSYNC for the peer. Follow
    # the guard variable to its assignment rather than trusting the name -- the
    # defect this replaces was the disable result being discarded entirely.
    remove_body = function(code, "max9296_remove")
    if remove_body and "max9296_drop_fsync_contract_locked" in remove_body:
        guard = re.search(
            r"if\s*\(\s*was_streaming\s*&&\s*!\s*(\w+)\s*(?:&&[^()]*)?\)\s*"
            r"max9296_drop_fsync_contract_locked",
            re.sub(r"\s+", " ", remove_body),
        )
        if not guard:
            failures.append("the remove-time release is not gated on a stop that reached the hardware")
        elif not re.search(
            guard.group(1) + r"\s*=\s*max9296_disable_stream_mipi", remove_body
        ):
            failures.append("the remove-time release is gated on something other than the disable result")

    # Placement, not just presence. max9296_drop_fsync_contract_locked() takes
    # the board power lock itself, so running it while that lock is held is a
    # self-deadlock -- and a check that only looks for the call accepts exactly
    # that. It also asserts peer->lock, so it cannot move past that unlock.
    if remove_body:
        drop_at = remove_body.find("max9296_drop_fsync_contract_locked(peer)")
        if drop_at >= 0:
            lock_at = remove_body.rfind("mutex_lock(&max9296_power_lock)", 0, drop_at)
            unlock_at = remove_body.rfind("mutex_unlock(&max9296_power_lock)", 0, drop_at)
            if not 0 <= lock_at < unlock_at:
                failures.append(
                    "the remove-time release runs while the board power lock is held"
                )
            if remove_body.find("mutex_unlock(&peer->lock)", drop_at) < 0:
                failures.append(
                    "the remove-time release runs after peer->lock is dropped"
                )
            # A client that streams without consuming its prepare lease keeps
            # prepare_lease_reserved set, and this stop ends the stream, not the
            # lease. Same shape as the timeout's not-streaming term, and for the
            # same reason: the state is unreachable only by another
            # repository's call order.
            head = re.sub(r"\s+", "", remove_body[:drop_at])
            if "!peer->prepare_lease_reserved" not in head:
                failures.append(
                    "the remove-time release does not preserve a lease-owned reservation"
                )

    # The lease timeout must release inside its can-arm branch: hoisted above
    # it, an expiry that ends nothing would still wipe the reservation.
    timeout_body = function(code, "max9296_prepare_lease_timeout")
    if timeout_body:
        guard_at = timeout_body.find("max9296_prepare_lease_can_arm_locked")
        drop_at = timeout_body.find("max9296_drop_fsync_contract_locked")
        if guard_at < 0:
            failures.append("the lease timeout no longer checks whether it can arm")
        elif not 0 <= guard_at < drop_at:
            failures.append("the lease-timeout release runs outside the can-arm guard")
        else:
            brace = timeout_body.find("{", guard_at)
            depth = 0
            for char in timeout_body[brace + 1 : drop_at] if brace >= 0 else "}":
                if char == "{":
                    depth += 1
                elif char == "}":
                    depth -= 1
                    if depth < 0:
                        failures.append(
                            "the lease-timeout release runs outside the can-arm guard"
                        )
                        break

    # Every release of a reservation must name which one it owns. Enumerated
    # rather than spot-checked: a new unguarded call site is the defect, and a
    # list of approved guards fails closed on one. The helper's own call is the
    # exception -- it is the guard, and it is the stream side's.
    # By position, not by text: the helper body contains the same call string,
    # so an `in helper_body` test would skip every other call site that spells
    # it identically and leave this check inspecting almost nothing.
    helper_at = code.find("static void max9296_drop_fsync_contract_if_idle_locked")
    helper_end = code.find("\nstatic ", helper_at + 8) if helper_at >= 0 else -1
    if helper_at < 0:
        failures.append("the idle-release helper is no longer locatable")
    if helper_end < 0:
        helper_end = len(code)
    # The expiry site adds a local not-streaming term, so the lease guard may
    # carry extra conjuncts; what it may not do is drop the ownership test.
    lease_guard = re.compile(r"if\(sensor->prepare_lease_reserved(?:&&[^()]*)?\)\{?$")
    # was_streaming names a stop this call performed, so it only answers for a
    # release inside the two functions that perform one. Adjacent text is not
    # enough: the same guard sitting before a release in some other function
    # would otherwise vouch for an owner it knows nothing about.
    stream_guard = re.compile(r"if\(was_streaming&&!\w+(?:&&[^()]*)?\)\{?$")
    stream_spans = []
    for name in ("max9296_s_stream", "max9296_remove"):
        at = code.find(f"static int {name}(")
        if at < 0:
            failures.append(f"{name} is no longer locatable")
            continue
        end = code.find("\nstatic ", at + 8)
        stream_spans.append((at, end if end > 0 else len(code)))
    inspected = 0
    for match in re.finditer(r"max9296_drop_fsync_contract_locked\s*\(\s*\w+\s*\)", code):
        if helper_at <= match.start() < helper_end:
            continue
        inspected += 1
        prefix = re.sub(r"\s+", "", code[: match.start()])
        stops_here = any(at <= match.start() < end for at, end in stream_spans)
        if not (
            lease_guard.search(prefix)
            or (stops_here and stream_guard.search(prefix))
        ):
            line = code[: match.start()].count("\n") + 1
            failures.append(
                f"a FSYNC release at max9296.c:{line} names no reservation it owns"
            )
    # Ownership has to be derived from the bind, not asserted. A bind that just
    # sets the flag true would satisfy every guard above while restoring exactly
    # the defect they exist for.
    fresh_binds = merged_binds = 0
    for assign in re.finditer(
        r"prepare_lease_reserved\s*(\|?)=([^;]*);", re.sub(r"\s+", " ", code)
    ):
        merges = assign.group(1) == "|"
        rhs = assign.group(2).strip()
        if rhs == "false":
            continue
        if "fsync_contract_epoch" not in rhs or "fsync_contract_fps" not in rhs:
            failures.append(
                "a prepare bind claims reservation ownership without comparing the bind"
            )
        elif merges:
            merged_binds += 1
        else:
            fresh_binds += 1
    # = and |= are not interchangeable. The bind that takes a fresh lease states
    # what it found; the bind under a lease already held must merge, because an
    # idempotent re-bind of the same rate changes nothing and would otherwise
    # erase ownership the lease already had -- re-orphaning the reservation.
    if fresh_binds < 1:
        failures.append("no prepare bind records taking the reservation fresh")
    if merged_binds < 1:
        failures.append("the existing-lease bind overwrites ownership instead of merging it")

    # The expiry site is the only release whose predicate does not already
    # exclude a streaming instance, so it carries the term itself. Pin it: the
    # reason it is safe to omit lives in another repository's call order.
    if timeout_body:
        head = re.sub(r"\s+", "", timeout_body[: timeout_body.find(
            "max9296_drop_fsync_contract_locked")])
        if "prepare_lease_reserved&&!sensor->streaming" not in head:
            failures.append(
                "the lease-timeout release does not exclude a streaming instance"
            )

    # reserved implies held. Every one of the five lease guards reads the flag
    # only under that test, so a clear of the lease that leaves the flag set is
    # the one place the invariant breaks -- and the next reader that is not
    # nested under it would release a reservation this instance no longer owns.
    squeezed_code = re.sub(r"\s+", "", code)
    lease_clears = [
        match.start()
        for match in re.finditer(r"prepare_lease_held=false;", squeezed_code)
    ]
    if len(lease_clears) < 7:
        failures.append(
            f"the lease-clear enumeration only reached {len(lease_clears)} sites"
        )
    for at in lease_clears:
        if "prepare_lease_reserved=false;" not in squeezed_code[at - 90 : at + 110]:
            failures.append("a lease clear leaves reservation ownership set")

    # A consumed lease hands the reservation to the stream side; leaving the
    # flag set would let a later cancel or expiry release what it no longer owns.
    power_body = function(code, "max9296_s_power")
    if not power_body:
        failures.append("max9296_s_power is no longer locatable")
    elif "prepare_lease_reserved = false" not in power_body:
        failures.append("a consumed lease keeps its reservation ownership")

    # A matcher that stops matching would pass this check in silence.
    if inspected < 7:
        failures.append(
            f"the FSYNC release enumeration only reached {inspected} call sites"
        )

    # Every release between the bind and the stream commit must go through the
    # guarded helper. `rfind("drop_fsync_contract")` above matches both names, so
    # converting one site to the unguarded call passes it -- and that call on a
    # repeat STREAMON of an already-streaming instance strips the reservation
    # while the kthread is still pulsing for it, which is the hazard the helper
    # exists for.
    # The span starts after the bind's own failure exit, not at the bind: that
    # exit is reached when the reservation was never taken, so it is the one
    # post-bind-call exit with nothing to give back.
    # No pre-bind exit may release. Those exits are reached before the bind, so
    # there is nothing of this call's to give back, and worker_errno and the
    # prepare-state gates are re-evaluated on a repeat STREAMON for an instance
    # the kthread is still pulsing for.
    enable_at = stream.find("if (enable) {")
    if not 0 <= enable_at < bind_at:
        failures.append("STREAMON no longer has a locatable enable branch")
    elif "drop_fsync_contract" in stream[enable_at:bind_at]:
        failures.append("a pre-bind STREAMON exit releases a reservation it never took")

    # Anchor on the bind statement's own terminating semicolon, not on the first
    # `)` after the call: the arguments may contain nested parentheses. Then
    # require `if (ret)` to be the next statement, tolerating braces -- a brace
    # style is not a missing check, and reporting it as one sent three messages
    # that were all false of the source.
    # The bind statement's own terminator: skip past its balanced arguments so a
    # `;` inside them (a statement expression) is not mistaken for it.
    bind_end = _statement_end(stream, bind_at)
    bind_failed = stream.find("goto out;", bind_at)
    # `if (ret)` must open the branch, but it may log or otherwise act before the
    # goto -- other exits in this driver do. Only a brace-free intervening
    # statement would change which code the goto is under, so require the brace
    # when anything follows.
    between = stream[bind_end + 1 : bind_failed] if bind_end >= 0 else ""
    head = re.match(r"\s*if\s*\(\s*ret\s*\)\s*(\{?)", between)
    bind_checked = bool(
        bind_end >= 0
        and bind_failed > bind_end
        and head
        and (head.group(1) == "{" or not between[head.end():].strip())
    )
    if not bind_checked:
        # Without the bind's own error check, a -ESTALE from the bind is ignored
        # and STREAMON walks on to commit the stream.
        failures.append("the shared-cadence bind no longer checks its own result")
    commit_at = stream.find("sensor->streaming = true", bind_at)
    if commit_at < 0:
        failures.append("STREAMON no longer commits the stream")
    if bind_failed < 0:
        failures.append("STREAMON no longer has a bind failure exit")
    # The span scan is the only coverage for the prepare-hardware and crop-replay
    # exits, so it must not depend on the verdict above. When the bind's own exit
    # cannot be located, fall back to the bind call itself: that only widens the
    # span, and the widened region's one extra exit is the bind failure, which a
    # release there would be a defect anyway.
    if commit_at >= 0:
        span_at = (
            bind_failed + len("goto out;") if bind_checked and bind_failed >= 0 else bind_at
        )
        span = stream[span_at:commit_at]
        # Every release in the span carries the same guard. The two-token loop
        # above reaches only the exits it names; an inverted guard at any of the
        # others both strands what the start took and frees what it only
        # re-confirmed, which is the pair this rule exists to prevent.
        for match in re.finditer(
            r"max9296_drop_fsync_contract_if_idle_locked\(", span
        ):
            if not _ownership_guarded(span[: match.start()]):
                failures.append(
                    "a post-bind STREAMON exit releases without the ownership guard"
                )
        if "max9296_drop_fsync_contract_locked(" in span:
            failures.append(
                "a post-bind STREAMON exit releases without exempting a streaming instance"
            )
        # And every exit in that span must release at all -- the two-token loop
        # above only reaches the two exits it names.
        for match in re.finditer(r"goto out;", span):
            at = match.start()
            if span_at == bind_at and at == bind_failed - bind_at:
                # The bind's own exit, pulled in by the fallback. It reserved
                # nothing, and the check 20 lines up forbids releasing there.
                continue
            release = span.rfind("max9296_drop_fsync_contract_if_idle_locked", 0, at)
            if release < 0 or not _same_block(span[release:at]):
                line = code.count("\n", 0, stream_at + span_at + at) + 1
                failures.append(
                    f"the post-bind exit at max9296.c:{line} does not release the FSYNC reservation"
                )

    # The helper takes the fsync-config lock and then the power lock, so a call
    # made while the power lock is held self-deadlocks on a non-recursive mutex.
    # The STREAMOFF release has carried this check from the start; the post-bind
    # sites depend on the same ordering and nothing enforced it.
    if commit_at >= 0:
        commit_lock = stream.rfind("mutex_lock(&max9296_power_lock)", bind_at, commit_at)
        commit_unlock = stream.find("mutex_unlock(&max9296_power_lock)", commit_lock)
        if commit_lock < 0 or not (commit_lock < commit_unlock < commit_at):
            failures.append("STREAMON no longer commits under the power lock")
        else:
            held = stream[commit_lock:commit_unlock]
            if "drop_fsync_contract" in held:
                failures.append(
                    "a post-bind STREAMON exit releases while holding the power lock"
                )

    # pixel_rate is derived on read, not propagated. Three things make that
    # true and all three have to hold together: the control is VOLATILE so the
    # framework asks, g_volatile_ctrl answers for it, and nothing writes the
    # stored value any more -- a leftover write would read as "this is how it
    # stays current", which is the one-way update #85 is about.
    volatile_ctrl = function(code, "max9296_g_volatile_ctrl")
    # Only the pixel_rate arm: another volatile control added later must not be
    # able to satisfy these checks on this one's behalf.
    rate_case = ""
    if volatile_ctrl:
        at = volatile_ctrl.find("V4L2_CID_PIXEL_RATE")
        if at >= 0:
            end = volatile_ctrl.find("case ", at)
            rate_case = volatile_ctrl[at:] if end < 0 else volatile_ctrl[at:end]

    sink = None
    if not volatile_ctrl:
        failures.append("the volatile control handler is no longer locatable")
    elif not rate_case:
        failures.append("pixel_rate is not derived on read")
    elif not re.search(r"\*\s*ctrl->p_new\.p_s64\s*=", rate_case):
        # ctrl->val is the wrong sink for an INTEGER64: get_ctrl() copies p_cur
        # into p_new, calls this handler, then returns p_new, so a write to
        # ctrl->val leaves the read returning the stale stored value.
        failures.append("the pixel_rate read does not answer through p_new.p_s64")
    else:
        # Name the callee from the sink rather than pinning one spelling: a
        # rename is semantics-preserving and must stay covered, while the facts
        # below -- what it reads, and that it stays silent -- are what matter.
        sink = re.search(
            r"\*\s*ctrl->p_new\.p_s64\s*=\s*([A-Za-z_]\w*)\s*\(", rate_case
        )
        if not sink:
            failures.append("the pixel_rate read does not derive from the current rate")

    if sink:
        derivation = function(code, sink.group(1))
        if not derivation:
            failures.append(f"the pixel_rate read calls {sink.group(1)}, which is not locatable")
        else:
            if "->fps" not in derivation:
                failures.append("the pixel_rate read does not derive from the current rate")
            if not ("current_mode->width" in derivation
                    and "current_mode->height" in derivation):
                failures.append("the pixel_rate read does not derive from the current mode")
            # The volatile read runs with the ctrl handler's lock held, and this
            # driver aliases that lock to sensor->lock, the mutex that also
            # serializes s_stream and the prepare transaction. Userspace can spin
            # VIDIOC_G_EXT_CTRLS, so logging here is unbounded kernel output
            # inside that critical section.
            if "printk" in derivation:
                failures.append("the pixel_rate read logs while holding the control handler lock")

    # Both flags, however they are spelled -- one |= or two set the same bits.
    flags_writes = " ".join(
        re.findall(r"pixel_rate->flags[^;]*;", re.sub(r"\s+", " ", code))
    )
    for flag in ("V4L2_CTRL_FLAG_READ_ONLY", "V4L2_CTRL_FLAG_VOLATILE"):
        if flag not in flags_writes:
            failures.append(f"pixel_rate does not carry {flag}")

    # Any instance's control, not just this sensor's: propagating to the peer is
    # the one-way update this change removed, and the peer is exactly where the
    # shared-FSYNC transaction cannot take the lock it would need.
    if re.search(r"s_ctrl_int64\s*\(\s*[A-Za-z_][\w>.\-]*ctrls\.pixel_rate", code):
        failures.append("pixel_rate is still propagated as well as derived")

    # sensor->current_mode is dereferenced without a NULL check in several
    # readers, so the comment at its declaration states the invariant that makes
    # that safe. Pin the three facts it rests on, or the comment rots silently.
    # Any identifier's field, not just sensor->: a peer-> store is exactly what
    # would make the new pixel_rate read dereference NULL on the other instance.
    # `=(?!=)` so a `== NULL` comparison is not counted as a writer -- naming a
    # writer that does not exist sends the next reader looking for nothing.
    mode_writes = [
        match.start()
        for match in re.finditer(r"[A-Za-z_]\w*->current_mode\s*=(?!=)", code)
    ]
    probe_body = function(code, "max9296_probe")
    if not probe_body:
        failures.append("max9296_probe is no longer locatable")
    elif len(mode_writes) != 3:
        # Enumerated at the time of writing: probe, set_fmt, and the prepare
        # fingerprint. A fourth writer has to be checked against the invariant.
        failures.append(
            f"current_mode now has {len(mode_writes)} writers, not the three enumerated"
        )
    else:
        # (a) No writer stores NULL.
        for at in mode_writes:
            assignment = code[at : code.find(";", at)]
            if re.search(r"=\s*NULL\b", assignment):
                failures.append("current_mode is assigned NULL somewhere")
        # (b) probe stores it before its first consumer, and (c) before any V4L2
        #     entry point can run.
        probe_store = probe_body.find("sensor->current_mode =")
        first_consumer = probe_body.find("max9296_init_controls(sensor)")
        registration = probe_body.find("v4l2_async_register_subdev_sensor_common")
        if probe_store < 0:
            failures.append("probe no longer stores an initial current_mode")
        elif not 0 <= probe_store < first_consumer:
            failures.append("probe builds controls before storing current_mode")
        elif not probe_store < registration:
            failures.append("probe publishes the subdev before storing current_mode")

    remove_power_lock = remove.find("mutex_lock(&max9296_power_lock)")
    remove_dying = remove.find("WRITE_ONCE(sensor->dying, true)")
    remove_power_unlock = remove.find("mutex_unlock(&max9296_power_lock)")
    unregister = remove.find("v4l2_async_unregister_subdev")
    request_lock = remove.find("mutex_lock(&sensor->prepare_request_lock)")
    cancel_work = remove.find("cancel_delayed_work_sync")
    reconcile_lock = remove.find("mutex_lock(&sensor->lock)", cancel_work)
    request_unlock = remove.find("mutex_unlock(&sensor->prepare_request_lock)")
    if not (
        0 <= remove_power_lock < remove_dying < remove_power_unlock < unregister
        < request_lock < cancel_work < reconcile_lock < request_unlock
    ):
        failures.append("remove does not atomically withdraw, drain, then reconcile")

    remove_prepare_attr = remove.find(
        "device_remove_file(&client->dev, &dev_attr_prepare)"
    )
    if not (0 <= remove_dying < remove_prepare_attr < unregister < request_lock):
        failures.append(
            "normal remove must close admission, drain prepare sysfs, unregister, "
            "then drain expiry"
        )

    create_prepare = probe.find(
        "device_create_file(&client->dev, &dev_attr_prepare)"
    )
    register_subdev = probe.find("v4l2_async_register_subdev_sensor_common")
    remove_prepare = probe.find(
        "device_remove_file(&client->dev, &dev_attr_prepare)", register_subdev
    )
    remove_health = probe.find(
        "device_remove_file(&client->dev, &dev_attr_health_raw)", register_subdev
    )
    if not (
        0 <= create_prepare < register_subdev < remove_prepare < remove_health
    ):
        failures.append("prepare attribute probe setup/unwind is not reverse ordered")

    if "kthread_run(max9296_fw_init" in stream:
        failures.append("s_stream still creates the serial firmware waiter thread")
    if "sensor->state.firmware = MAX9296_STATE_DONE" in function(
        code, "max9296_fw_work_handler"
    ):
        failures.append("firmware worker still reports failure as DONE")
    if loadfw and loadfw.count("release_firmware(fw)") < 3:
        failures.append("firmware error exits do not all release the image")

    # Reset GPIO acquisition is itself part of the board-global power
    # transaction.  The users==0 decision, descriptor request, and publication
    # must share the same lock so a concurrent first/last user cannot change the
    # required GPIOD flags between observation and request.
    acquire_lock = acquire_reset.find("mutex_lock(&max9296_power_lock)")
    acquire_users = acquire_reset.find("max9296_power_users", acquire_lock)
    acquire_asis = acquire_reset.find("GPIOD_ASIS", acquire_users)
    acquire_cold = acquire_reset.find("GPIOD_OUT_HIGH", acquire_users)
    acquire_gpio = acquire_reset.find("gpiod_get_optional", acquire_users)
    acquire_action = acquire_reset.find("devm_add_action", acquire_gpio)
    acquire_publish = acquire_reset.rfind("max9296_board_reset_gpio")
    acquire_unlock = acquire_reset.find("mutex_unlock(&max9296_power_lock)")
    if not (
        0 <= acquire_lock < acquire_users
        and acquire_users < acquire_asis < acquire_gpio
        and acquire_users < acquire_cold < acquire_gpio
        and acquire_gpio < acquire_action < acquire_publish < acquire_unlock
    ):
        failures.append(
            "reset GPIO probe must lock users decision, ASIS/cold request, "
            "devm cleanup, and publication"
        )
    if "devm_gpiod_get_optional" in acquire_reset:
        failures.append(
            "active owner unbind must not devm-release the shared reset descriptor"
        )
    if "gpiod_get_optional(dev" not in acquire_reset:
        failures.append("shared reset acquisition is not persistently owned")
    action_failure = acquire_reset.find("if (ret)", acquire_action)
    failure_active_users = acquire_reset.find(
        "max9296_power_users > 0", action_failure
    )
    failure_retain = acquire_reset.find(
        "max9296_board_reset_gpio = reset_gpio", failure_active_users
    )
    failure_put = acquire_reset.find("gpiod_put(reset_gpio)", failure_retain)
    if not (
        0 <= acquire_action < action_failure < failure_active_users
        < failure_retain < failure_put < acquire_publish
    ):
        failures.append(
            "cleanup-action allocation failure can unrequest an active shared reset"
        )
    if "max9296_acquire_reset_gpio(sensor)" not in probe:
        failures.append("probe bypasses serialized shared-reset acquisition")
    if 'devm_gpiod_get_optional(dev, "reset", GPIOD_OUT_HIGH)' in probe:
        failures.append("probe still unconditionally asserts shared reset on rebind")
    if (
        "mutex_lock(&max9296_power_lock)" not in release_reset
        or "max9296_power_users > 0" not in release_reset
        or "max9296_board_reset_owner = NULL" not in release_reset
        or "max9296_put_orphaned_reset_gpio_locked" not in release_reset
        or "gpiod_put" not in put_orphaned_reset
    ):
        failures.append(
            "reset-owner detach does not retain active ownership or release idle GPIO"
        )
    if code.find("static DEFINE_MUTEX(max9296_power_lock)") > code.find(
        "static int max9296_acquire_reset_gpio"
    ):
        failures.append("reset acquisition is defined before its board lock")

    reset_lock_assert = prepare_reset.find("lockdep_assert_held(&max9296_power_lock)")
    reset_lookup = prepare_reset.find("max9296_board_reset_gpio", reset_lock_assert)
    reset_direction = prepare_reset.find("gpiod_direction_output", reset_lookup)
    reset_error = prepare_reset.find("return ret", reset_direction)
    if not (0 <= reset_lock_assert < reset_lookup < reset_direction < reset_error):
        failures.append(
            "actual power transitions must make the ASIS reset descriptor output "
            "and propagate direction errors"
        )
    if "max9296_prepare_reset_gpio_locked" not in reset:
        failures.append("first power-on/reset does not prepare the ASIS descriptor")
    if "return ret" not in set_power_on:
        failures.append("power-on hides shared reset direction/setup errors")
    if (
        "max9296_prepare_reset_gpio_locked" not in set_power_off
        or "return ret" not in set_power_off
    ):
        failures.append("last power-off hides shared reset direction/setup errors")

    board_lock = board_power.find("mutex_lock(&max9296_power_lock)")
    epoch_advance = board_power.find("max9296_hw_epoch++", board_lock)
    physical_on = board_power.find("max9296_set_power_on(sensor)", epoch_advance)
    physical_off = board_power.find("max9296_set_power_off(sensor)", epoch_advance)
    board_unlock = board_power.rfind("mutex_unlock(&max9296_power_lock)")
    if not (
        0 <= board_lock < epoch_advance < physical_on < board_unlock
        and epoch_advance < physical_off < board_unlock
    ):
        failures.append(
            "a real reset/power transition can occur without epoch invalidation "
            "under the board lock"
        )
    failed_on = board_power.find("if (ret && on)", physical_off)
    failed_owner_clear = board_power.find("max9296_power_users = 0", failed_on)
    failed_power_safe = board_power.find(
        "max9296_power(sensor, false)", failed_owner_clear
    )
    if not (
        0 <= physical_on < failed_on < failed_owner_clear < failed_power_safe
        < board_unlock
    ):
        failures.append(
            "failed reset direction/setup must release first-user ownership and "
            "fail closed with PWDN inactive"
        )
    if "max9296_put_orphaned_reset_gpio_locked" not in board_power:
        failures.append("last-off does not release an orphaned persistent reset GPIO")
    if "max9296_put_orphaned_reset_gpio_locked" not in remove:
        failures.append("final remove accounting leaks an orphaned persistent reset GPIO")

    dts_code = code_only(DTS.read_text(encoding="utf-8"))
    owner_node = dts_code.find("max9296_0:")
    peer_node = dts_code.find("max9296_1:", owner_node)
    peer_end = dts_code.find("};", peer_node)
    if not (
        0 <= owner_node < peer_node < peer_end
        and "reset-gpios" in dts_code[owner_node:peer_node]
        and "reset-gpios" not in dts_code[peer_node:peer_end]
    ):
        failures.append("DTS shared-reset ownership is no longer max9296_0-only")

    # The document calls this line the v1 machine-readable contract, so a
    # consumer may parse it by position. Take both sides from their real sources
    # and compare the whole key order. The check this replaces looked for three
    # fragments and split exactly where a field was missing, so it accepted a
    # documented line the driver has never emitted: crop_enable sits between
    # enable and errno in the driver and was absent from the example, which puts
    # a positional parser one field off from errno onward.
    status_format = re.search(r'"(state=%s generation=[^"]*?)\\n"', source)
    if not status_format:
        failures.append("prepare read ABI has no stable key=value status line")
    else:
        driver_keys = [
            token.split("=", 1)[0] for token in status_format.group(1).split()
        ]
        documented = [
            line
            for line in PREPARE_DOC.read_text(encoding="utf-8").splitlines()
            if line.startswith("state=READY ")
        ]
        if len(documented) != 1:
            failures.append(
                "the ABI document no longer shows exactly one status-line example"
            )
        else:
            doc_keys = [token.split("=", 1)[0] for token in documented[0].split()]
            if doc_keys != driver_keys:
                failures.append(
                    "the documented status line and the driver disagree on the "
                    "field order the document declares to be the v1 contract"
                )
            # Both sides against a fixed sequence as well, so a commit that
            # changes the driver and the example together cannot slip a
            # positional break past their agreement.
            if driver_keys != list(V1_STATUS_KEYS):
                failures.append(
                    "the driver's status line no longer emits the v1 key sequence"
                )
            if doc_keys != list(V1_STATUS_KEYS):
                failures.append(
                    "the documented status line no longer shows the v1 key sequence"
                )


def main() -> int:
    failures: list[str] = []
    check_model(failures)
    check_source(SOURCE.read_text(encoding="utf-8"), failures)
    if failures:
        for failure in failures:
            print(f"FAIL: {failure}", file=sys.stderr)
        return 1
    print("PASS: parallel prepare ABI and power ownership contract")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
