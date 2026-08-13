"""Measure continuous move tuning values for a PTZ camera.

Cameras that do not support ONVIF FOV RelativeMove are driven by Frigate using
timed continuous moves, which need to know how long the motor must run to travel
one full frame. This script measures that by moving the camera for known
durations and comparing video frames from before and after each move.

Run it against a static, well lit scene with plenty of texture. Blank walls and
moving subjects both produce unusable measurements.

Example:

    python3 testing-scripts/ptz_continuous_tune.py \\
        --host 192.168.1.100 --user frigate --password secret \\
        --stream rtsp://frigate:secret@192.168.1.100:554/h264Preview_01_sub \\
        --preset home

The camera moves during this script. Stop any other software that controls the
same camera before running it.
"""

import argparse
import asyncio
import logging
import sys
import time
from dataclasses import dataclass
from importlib.util import find_spec
from pathlib import Path

import cv2
import numpy as np
from onvif import ONVIFCamera

from frigate.util.builtin import find_by_key

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("ptz_tune")

# seconds to wait after a move before trusting the stream to show the new view
SETTLE_SECONDS = 1.5

# seconds spent reading frames to get past buffered pre-move video
FLUSH_SECONDS = 2.0

# fraction of feature matches that must agree on the same movement for the
# measurement to be trusted. A person or animal moving through a large part of
# the shot legitimately pushes this down, so it is deliberately permissive: the
# matches that agree are the static background, which is what we want to track.
MIN_AGREEMENT = 0.35

# frames with fewer detected features than this are too plain to measure against
MIN_FEATURES = 12

# a move that shifts the view less than this fraction of the frame is too small
# to measure reliably
MIN_SHIFT_FRACTION = 0.02


@dataclass
class Measurement:
    duration: float
    shift_fraction: float
    fov_seconds: float
    agreement: float


class Camera:
    """Minimal ONVIF PTZ wrapper for the movements this script needs."""

    def __init__(self, host: str, port: int, user: str, password: str) -> None:
        self.host = host
        self.port = port
        self.user = user
        self.password = password
        self.camera: ONVIFCamera | None = None
        self.ptz = None
        self.token: str | None = None

    async def connect(self) -> None:
        # the bundled WSDL files are not on the default search path, so point at
        # them the same way Frigate does
        self.camera = ONVIFCamera(
            self.host,
            self.port,
            self.user,
            self.password,
            wsdl_dir=str(Path(find_spec("onvif").origin).parent / "wsdl"),
        )
        await self.camera.update_xaddrs()

        media = await self.camera.create_media_service()
        self.ptz = await self.camera.create_ptz_service()

        profiles = await media.GetProfiles()
        for profile in profiles:
            if getattr(profile, "PTZConfiguration", None):
                self.token = profile.token
                break

        if self.token is None:
            raise RuntimeError("No media profile with a PTZ configuration was found")

    async def report_capabilities(self) -> bool:
        """Log what the camera supports. Returns True if emulation is needed."""
        nodes = await self.ptz.GetNodes()
        spaces = nodes[0].SupportedPTZSpaces

        has_relative = bool(getattr(spaces, "RelativePanTiltTranslationSpace", None))
        has_absolute = bool(getattr(spaces, "AbsolutePanTiltPositionSpace", None))
        has_continuous = bool(getattr(spaces, "ContinuousPanTiltVelocitySpace", None))

        fov = False
        if has_relative:
            fov = any(
                "TranslationSpaceFov" in space["URI"]
                for space in spaces.RelativePanTiltTranslationSpace
            )

        logger.info("Camera PTZ support:")
        logger.info("  ContinuousMove pan/tilt : %s", has_continuous)
        logger.info("  RelativeMove pan/tilt   : %s", has_relative)
        logger.info("  RelativeMove FOV space  : %s", fov)
        logger.info("  AbsoluteMove pan/tilt   : %s", has_absolute)

        # MoveStatus is nested inside the response, so search for it the same way
        # Frigate does rather than guessing at the shape
        capabilities = await self.ptz.GetServiceCapabilities()
        move_status = find_by_key(vars(capabilities), "MoveStatus")
        logger.info("  MoveStatus reporting    : %s", move_status)

        if not move_status or str(move_status).lower() != "true":
            logger.warning(
                "  Autotracking needs MoveStatus, which this camera does not report."
            )

        if fov:
            logger.info(
                "\nThis camera supports FOV RelativeMove natively, so it does not need "
                "continuous move tuning. Leave movement_mode at its default."
            )
        elif not has_continuous:
            logger.error(
                "\nThis camera supports neither FOV RelativeMove nor ContinuousMove "
                "pan/tilt. Autotracking cannot work with it."
            )
            sys.exit(1)
        else:
            logger.info(
                "\nThis camera has no positional move command, so Frigate must use "
                "timed continuous moves. Set movement_mode to continuous."
            )

        return not fov and has_continuous

    async def move(self, x: float, y: float, zoom: float, duration: float) -> None:
        request = self.ptz.create_type("ContinuousMove")
        request.ProfileToken = self.token

        velocity: dict = {}
        if x or y:
            velocity["PanTilt"] = {"x": x, "y": y}
        if zoom:
            velocity["Zoom"] = {"x": zoom}
        request.Velocity = velocity

        await self.ptz.ContinuousMove(request)
        await asyncio.sleep(duration)
        await self.ptz.Stop({"ProfileToken": self.token, "PanTilt": True, "Zoom": True})

    async def move_status(self) -> str | None:
        request = self.ptz.create_type("GetStatus")
        request.ProfileToken = self.token
        status = await self.ptz.GetStatus(request)

        move_status = getattr(status, "MoveStatus", None)
        if move_status is None:
            return None
        return getattr(move_status, "PanTilt", None) or str(move_status)

    async def goto_preset(self, preset: str) -> None:
        presets = await self.ptz.GetPresets({"ProfileToken": self.token})

        for entry in presets:
            name = entry.Name
            if isinstance(name, bytes):
                name = name.decode("utf-8", errors="replace")
            if name and name.lower() == preset.lower():
                await self.ptz.GotoPreset(
                    {"ProfileToken": self.token, "PresetToken": entry.token}
                )
                await asyncio.sleep(SETTLE_SECONDS * 2)
                return

        available = ", ".join(str(entry.Name) for entry in presets)
        raise RuntimeError(
            f"Preset '{preset}' not found. Available presets: {available}"
        )

    async def close(self) -> None:
        if self.camera is not None:
            await self.camera.close()


def grab_frame(capture: cv2.VideoCapture) -> np.ndarray:
    """Return a current frame, reading past anything buffered from before the move.

    Network video arrives a second or more behind, so a fixed number of reads is
    not enough to guarantee the frame is from after the camera stopped. Reading
    for a fixed stretch of wall clock time is, whatever the frame rate.
    """
    frame = None
    deadline = time.monotonic() + FLUSH_SECONDS

    while time.monotonic() < deadline:
        ok, latest = capture.read()
        if ok:
            frame = latest

    if frame is None:
        raise RuntimeError("Could not read a frame from the stream")

    return cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)


def measure_shift(before: np.ndarray, after: np.ndarray) -> tuple[float, float, float]:
    """Return how far the scene moved between two frames, in pixels.

    Matches features between the frames and fits a single translation to them,
    discarding the ones that disagree. A person or animal moving through the shot
    produces its own set of matches, and a whole-image method such as phase
    correlation averages those in and reports the wrong distance, or no distance
    at all when the subject is large. Rejecting them as outliers keeps the
    measurement usable on a scene that is not perfectly still.

    Returns the horizontal shift, the vertical shift, and the fraction of matches
    that agreed, which serves as a confidence value.
    """
    detector = cv2.ORB_create(nfeatures=2000)
    before_u8 = before.astype(np.uint8)
    after_u8 = after.astype(np.uint8)

    before_keypoints, before_descriptors = detector.detectAndCompute(before_u8, None)
    after_keypoints, after_descriptors = detector.detectAndCompute(after_u8, None)

    if (
        before_descriptors is None
        or after_descriptors is None
        or len(before_keypoints) < MIN_FEATURES
        or len(after_keypoints) < MIN_FEATURES
    ):
        return 0.0, 0.0, 0.0

    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
    matches = [
        pair[0]
        for pair in matcher.knnMatch(before_descriptors, after_descriptors, k=2)
        if len(pair) == 2 and pair[0].distance < 0.75 * pair[1].distance
    ]

    if len(matches) < MIN_FEATURES:
        return 0.0, 0.0, 0.0

    source = np.float32([before_keypoints[m.queryIdx].pt for m in matches])
    target = np.float32([after_keypoints[m.trainIdx].pt for m in matches])

    # a pan or tilt is a translation, so fitting only that leaves anything moving
    # independently in the scene to be rejected
    transform, inliers = cv2.estimateAffinePartial2D(
        source, target, method=cv2.RANSAC, ransacReprojThreshold=3.0
    )

    if transform is None or inliers is None:
        return 0.0, 0.0, 0.0

    confidence = float(inliers.sum()) / len(matches)
    return float(transform[0, 2]), float(transform[1, 2]), confidence


async def measure_axis(
    camera: Camera,
    capture: cv2.VideoCapture,
    axis: str,
    speed: float,
    durations: list[float],
    preset: str | None,
    repeats: int,
) -> tuple[list[Measurement], bool]:
    """Measure seconds per frame of travel for one axis.

    Each duration is measured several times, alternating direction. Alternating
    keeps the camera near where it started, which matters because these cameras
    run out of travel quickly on the tilt axis and a camera pressed against its
    end stop reports no movement at all. Taking the median of the repeats also
    discards the occasional bad frame match.
    """
    measurements: list[Measurement] = []
    inverted_votes = 0
    direction_samples = 0

    if preset:
        await camera.goto_preset(preset)

    for duration in durations:
        fractions: list[float] = []
        agreements: list[float] = []

        for attempt in range(repeats):
            direction = 1.0 if attempt % 2 == 0 else -1.0

            before = grab_frame(capture)
            x = speed * direction if axis == "pan" else 0.0
            y = speed * direction if axis == "tilt" else 0.0
            await camera.move(x, y, 0.0, duration)

            await asyncio.sleep(SETTLE_SECONDS)
            after = grab_frame(capture)

            dx, dy, agreement = measure_shift(before, after)
            height, width = before.shape
            shift = dx if axis == "pan" else dy
            extent = width if axis == "pan" else height
            fraction = abs(shift) / extent

            if agreement < MIN_AGREEMENT or fraction < MIN_SHIFT_FRACTION:
                continue

            # Frigate sends a positive pan to turn the camera right, which pushes
            # the scene left, and a positive tilt to turn it up, which pushes the
            # scene down. Anything else means the axis is wired the other way.
            expected_positive = (direction > 0) if axis == "tilt" else (direction < 0)
            direction_samples += 1
            if (shift > 0) != expected_positive:
                inverted_votes += 1

            fractions.append(fraction)
            agreements.append(agreement)

        if not fractions:
            logger.warning(
                "  %.2fs: no usable measurement from %d attempts. The scene may be "
                "too plain or too busy, or the camera may be at the end of its travel.",
                duration,
                repeats,
            )
            continue

        fraction = float(np.median(fractions))
        agreement = float(np.median(agreements))
        fov_seconds = duration / fraction
        measurements.append(Measurement(duration, fraction, fov_seconds, agreement))

        logger.info(
            "  %.2fs: moved %.1f%% of the frame (%d/%d usable, %.0f%% agreement) "
            "-> %.2fs per full frame",
            duration,
            fraction * 100,
            len(fractions),
            repeats,
            agreement * 100,
            fov_seconds,
        )

    return measurements, inverted_votes > direction_samples / 2


def drop_saturated(measurements: list[Measurement]) -> list[Measurement]:
    """Remove measurements where the camera ran into its mechanical limit.

    Past the end of an axis's travel the camera stops moving but keeps accepting
    the command, so longer durations report the same displacement as shorter
    ones. Those points would make the axis look far slower than it is.
    """
    ordered = sorted(measurements, key=lambda m: m.duration)
    usable: list[Measurement] = []

    for measurement in ordered:
        if usable and measurement.shift_fraction <= usable[-1].shift_fraction * 1.05:
            logger.warning(
                "  %.2fs moved no further than %.2fs did, so the camera reached the "
                "end of its travel. Ignoring this and any longer move.",
                measurement.duration,
                usable[-1].duration,
            )
            break
        usable.append(measurement)

    return usable


def fit_fov_seconds(measurements: list[Measurement]) -> float:
    """Seconds to travel one full frame, fitted across all usable measurements.

    Travel is proportional to duration, so this is a least squares fit of
    fraction = rate * duration constrained through the origin. Fitting all the
    points together rather than trusting any single one averages out the motor's
    ramp up and the jitter in each measurement.
    """
    numerator = sum(m.shift_fraction * m.duration for m in measurements)
    denominator = sum(m.duration**2 for m in measurements)

    if numerator <= 0 or denominator <= 0:
        return 0.0

    return denominator / numerator


async def verify_tuning(
    config_path: str, camera_name: str, stream: str, preset: str | None, repeats: int
) -> None:
    """Check tuning by driving real moves through Frigate and measuring them.

    Autotracking accuracy is hard to judge from a live scene, because a subject
    that keeps moving looks the same as a camera that overshoots. This commands
    known movements through Frigate's own code path with nothing else going on,
    so requested and actual travel can be compared directly.
    """
    # imported here so the measuring half of this script stays usable without a
    # Frigate config present
    from frigate.camera import PTZMetrics
    from frigate.config import FrigateConfig
    from frigate.ptz.onvif import (
        FRAME_WIDTHS_PER_MOVE_UNIT,
        OnvifCommandEnum,
        OnvifController,
    )

    with open(config_path) as handle:
        config = FrigateConfig.parse(handle)

    tuning = config.cameras[camera_name].onvif.continuous_move
    metrics = {camera_name: PTZMetrics(autotracker_enabled=True)}
    controller = OnvifController(config, metrics)

    # ONVIF is set up lazily on first use, so ask for it rather than waiting
    for _ in range(30):
        if camera_name in controller.cams:
            break
        await asyncio.sleep(1)

    controller.handle_command(camera_name, OnvifCommandEnum.init)

    for _ in range(30):
        if controller.cams.get(camera_name, {}).get("init"):
            break
        await asyncio.sleep(1)

    if not controller.cams.get(camera_name, {}).get("emulate_relative_move"):
        logger.error("%s is not using emulated moves, nothing to verify", camera_name)
        return

    capture = cv2.VideoCapture(stream, cv2.CAP_FFMPEG)
    capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    if not capture.isOpened():
        logger.error("Could not open stream: %s", stream)
        return

    logger.info("\nVerifying pan accuracy for %s", camera_name)
    logger.info(
        "  configured pan_fov_seconds=%.2f gain=%.2f dead_zone=%.2f",
        tuning.pan_fov_seconds,
        tuning.gain,
        tuning.dead_zone,
    )

    # magnitude -> observed travel as a fraction of the frame
    samples: dict[float, list[float]] = {}
    # (magnitude, expected fraction, median actual fraction, ratio) per magnitude
    ratios: list[tuple[float, float, float, float]] = []

    try:
        for magnitude in (0.4, 0.6, 0.8, 1.0):
            for attempt in range(repeats):
                # alternate direction so the camera stays near the preset
                requested = magnitude if attempt % 2 == 0 else -magnitude

                if preset:
                    controller.handle_command(
                        camera_name, OnvifCommandEnum.preset, preset
                    )
                    await asyncio.sleep(SETTLE_SECONDS * 3)

                before = grab_frame(capture)
                metrics[camera_name].frame_time.value = time.time()
                controller.handle_command(
                    camera_name,
                    OnvifCommandEnum.move_relative,
                    f"relative_{requested}_0",
                )
                await asyncio.sleep(SETTLE_SECONDS)
                after = grab_frame(capture)

                dx, _, agreement = measure_shift(before, after)
                if agreement < MIN_AGREEMENT:
                    continue

                samples.setdefault(magnitude, []).append(abs(dx) / before.shape[1])

        for magnitude, observed in sorted(samples.items()):
            # a request of 1.0 means the frame edge, which is half a frame from
            # the centre, and gain deliberately trims every move
            expected = magnitude * FRAME_WIDTHS_PER_MOVE_UNIT * tuning.gain
            actual = float(np.median(observed))
            ratio = actual / expected if expected else 0.0
            ratios.append((magnitude, expected, actual, ratio))
            logger.info(
                "  %.2f: expected %.1f%% of frame, moved %.1f%% (%d samples) -> %.2fx %s",
                magnitude,
                expected * 100,
                actual * 100,
                len(observed),
                ratio,
                "OVERSHOOT" if ratio > 1.15 else "undershoot" if ratio < 0.85 else "ok",
            )
    finally:
        capture.release()
        if preset:
            controller.handle_command(camera_name, OnvifCommandEnum.preset, preset)
            await asyncio.sleep(SETTLE_SECONDS * 2)
        controller.close()

    # A magnitude inside the dead zone is suppressed on purpose and travels
    # nothing, which would drag the fit below towards the origin
    moved = [row for row in ratios if row[2] >= MIN_SHIFT_FRACTION]

    if len(moved) < len(ratios):
        logger.info(
            "\n  (ignoring %d magnitude(s) suppressed by the dead zone)",
            len(ratios) - len(moved),
        )

    # Past roughly a quarter of a frame the before and after images share too
    # little for feature matching to resolve the displacement, and it settles on
    # a confident but wrong answer instead. That looks exactly like the camera
    # running out of travel, so drop the tail either way rather than fitting it.
    usable: list[tuple[float, float, float, float]] = []
    for row in sorted(moved):
        if usable and row[2] <= usable[-1][2] * 1.05:
            logger.warning(
                "\n  %.2f moved no further than %.2f did. Either the camera ran out of "
                "travel or the move outran what the frames can measure; ignoring this "
                "and anything larger.",
                row[0],
                usable[-1][0],
            )
            break
        usable.append(row)

    if len(usable) < 2:
        logger.warning("\nNot enough usable measurements to draw a conclusion.")
        return

    ratios = usable

    logger.info("\n%s", "=" * 60)

    within_tolerance = [r for _, _, _, r in ratios if 0.85 <= r <= 1.15]

    if len(ratios) < 3:
        # a two point fit is exactly determined, so noise sets the slope and the
        # suggested corrections are worthless. Judge the ratios directly instead.
        logger.info("Too few magnitudes to fit a trend; judging each on its own.")
        if len(within_tolerance) == len(ratios):
            logger.info("Every move landed within 15% of target. Tuning looks correct.")
        else:
            logger.info(
                "Some moves were off target. Re-run with a smaller dead_zone or more "
                "magnitudes to get enough points to fit a correction."
            )
        return

    # Fit actual_time = commanded_time + overhead. A motor that keeps coasting
    # after the stop command adds a fixed distance to every move, which shows up
    # as small moves overshooting proportionally far more than large ones. That
    # is a different fault from the timings simply being wrong, and averaging the
    # ratios together hides it, so check the trend rather than the mean.
    commanded = np.array(
        [
            m * FRAME_WIDTHS_PER_MOVE_UNIT * tuning.gain * tuning.pan_fov_seconds
            for m, _, _, _ in ratios
        ]
    )
    travelled = np.array([a * tuning.pan_fov_seconds for _, _, a, _ in ratios])
    slope, intercept = np.polyfit(commanded, travelled, 1)

    logger.info("Travel fits: actual = %.2f x commanded %+.3fs", slope, intercept)

    # Correct the scale first: a wrong pan_fov_seconds tilts the whole line and
    # makes the offset below meaningless.
    if abs(slope - 1.0) > 0.15:
        logger.info(
            "\nEvery move is %.2fx too %s. Scale pan_fov_seconds by %.2f: %.2f -> %.2f",
            slope,
            "long" if slope > 1 else "short",
            1 / slope,
            tuning.pan_fov_seconds,
            tuning.pan_fov_seconds / slope,
        )
        logger.info("Re-run this check afterwards to settle the offset.")
        return

    if abs(intercept) > 0.05:
        suggested = max(0.0, tuning.ramp_seconds - intercept)
        logger.info(
            "\nThe scale is right, but every move runs %.0fms %s regardless of size.",
            abs(intercept) * 1000,
            "long" if intercept > 0 else "short",
        )
        logger.info(
            "Change ramp_seconds from %.2f to %.2f", tuning.ramp_seconds, suggested
        )
        if suggested == 0.0 and intercept > 0:
            logger.info(
                "  ramp_seconds is already at zero, so the motor is coasting past "
                "the stop. Lower gain instead."
            )
        return

    logger.info("\nTuning looks correct, no change needed.")


async def main() -> None:
    parser = argparse.ArgumentParser(
        description="Measure PTZ continuous move tuning values"
    )
    parser.add_argument("--host", required=True, help="Camera ONVIF host or IP")
    parser.add_argument("--port", type=int, default=8000, help="Camera ONVIF port")
    parser.add_argument("--user", required=True, help="ONVIF username")
    parser.add_argument("--password", required=True, help="ONVIF password")
    parser.add_argument(
        "--stream",
        help="Video stream URL used to measure movement. Omit to only report capabilities.",
    )
    parser.add_argument(
        "--preset",
        help="Preset to return to before each measurement, keeping the camera on a known scene",
    )
    parser.add_argument("--speed", type=float, default=0.5, help="Velocity to test at")
    parser.add_argument(
        "--durations",
        default="0.2,0.3,0.4,0.6",
        help="Comma separated move durations in seconds",
    )
    parser.add_argument(
        "--repeats",
        type=int,
        default=3,
        help="Measurements per duration, alternating direction. More is slower but steadier.",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Instead of measuring, drive known moves through Frigate and report how accurate they were",
    )
    parser.add_argument(
        "--config",
        default="/config/config.yml",
        help="Frigate config to load for --verify",
    )
    parser.add_argument(
        "--camera",
        help="Camera name in the Frigate config, for --verify",
    )
    parser.add_argument(
        "--axis",
        choices=["pan", "tilt", "both"],
        default="both",
        help="Which axis to measure",
    )
    args = parser.parse_args()

    if args.verify:
        if not args.camera or not args.stream:
            parser.error("--verify needs --camera and --stream")
        await verify_tuning(
            args.config, args.camera, args.stream, args.preset, args.repeats
        )
        return

    camera = Camera(args.host, args.port, args.user, args.password)
    await camera.connect()

    try:
        needs_emulation = await camera.report_capabilities()

        # A camera that never reports MOVING gives Frigate no way to know when a
        # move finished, so check it explicitly rather than assuming.
        logger.info("\nChecking whether MoveStatus changes during a move...")
        move_task = asyncio.create_task(camera.move(args.speed, 0.0, 0.0, 1.5))
        await asyncio.sleep(0.5)
        during = await camera.move_status()
        await move_task
        await asyncio.sleep(SETTLE_SECONDS)
        after = await camera.move_status()
        logger.info("  MoveStatus during move: %s, after move: %s", during, after)

        if during != "MOVING":
            logger.warning(
                "  Camera did not report MOVING while it was moving. Frigate will "
                "fall back to its own timers to decide when a move is finished."
            )

        if not args.stream:
            logger.info("\nPass --stream to measure movement timing.")
            return

        if not needs_emulation:
            logger.info("\nSkipping measurements, this camera does not need them.")
            return

        capture = cv2.VideoCapture(args.stream, cv2.CAP_FFMPEG)
        capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)

        if not capture.isOpened():
            logger.error("Could not open stream: %s", args.stream)
            sys.exit(1)

        durations = [float(value) for value in args.durations.split(",")]
        axes = ["pan", "tilt"] if args.axis == "both" else [args.axis]
        results: dict[str, tuple[list[Measurement], bool]] = {}

        try:
            for axis in axes:
                logger.info("\nMeasuring %s at speed %.2f...", axis, args.speed)
                results[axis] = await measure_axis(
                    camera,
                    capture,
                    axis,
                    args.speed,
                    durations,
                    args.preset,
                    args.repeats,
                )
        finally:
            capture.release()
            if args.preset:
                await camera.goto_preset(args.preset)

        logger.info("\n%s", "=" * 60)
        logger.info("Suggested configuration")
        logger.info("%s", "=" * 60)
        logger.info("onvif:")
        logger.info("  movement_mode: continuous")
        logger.info("  continuous_move:")

        for axis in axes:
            measurements, inverted = results[axis]

            if not measurements:
                logger.warning(
                    "  # %s: no usable measurements, see the warnings above", axis
                )
                continue

            usable = drop_saturated(measurements)
            fov_seconds = fit_fov_seconds(usable)

            if not usable or fov_seconds <= 0:
                logger.warning(
                    "  # %s: measurements did not fit, see the warnings above", axis
                )
                continue

            logger.info("    %s_speed: %s", axis, args.speed)
            logger.info("    %s_fov_seconds: %.2f", axis, fov_seconds)
            logger.info("    invert_%s: %s", axis, str(inverted).lower())
            logger.info(
                "    # %s: fitted across %d of %d measurements (%s)",
                axis,
                len(usable),
                len(measurements),
                ", ".join(
                    f"{m.duration:.2f}s->{m.shift_fraction * 100:.0f}%" for m in usable
                ),
            )
    finally:
        await camera.close()


if __name__ == "__main__":
    asyncio.run(main())
