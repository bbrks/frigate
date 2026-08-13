"""Tests for driving PTZ cameras that only support ONVIF ContinuousMove.

Many PTZs (most Reolink models among them) implement no positional move command
at all: no RelativeMove and no AbsoluteMove, only ContinuousMove, and their
GetStatus carries no Position. Frigate's autotracker is built entirely on FOV
RelativeMove, so for these cameras a relative move is emulated by running the
motor at a known velocity for a computed duration.

These tests cover the emulation math, when it engages, and that it never engages
for a camera whose firmware supports the real command.
"""

import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from frigate.camera import PTZMetrics
from frigate.config import FrigateConfig
from frigate.ptz.onvif import OnvifController, _scaled_velocity

CAMERA = "ptz_cam"

FOV_URI = "http://www.onvif.org/ver10/tptz/PanTiltTranslationSpaceFov"


class _AttrDict(dict):
    """Zeep objects allow both attribute and item access; the ONVIF code uses both."""

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError as error:
            raise AttributeError(name) from error


def _config(**continuous_move) -> FrigateConfig:
    onvif: dict = {"host": "10.0.0.1"}

    if continuous_move:
        onvif["movement_mode"] = continuous_move.pop("movement_mode", "auto")
        if continuous_move:
            onvif["continuous_move"] = continuous_move

    return FrigateConfig(
        **{
            "mqtt": {"enabled": False},
            "cameras": {
                CAMERA: {
                    "ffmpeg": {
                        "inputs": [
                            {"path": "rtsp://10.0.0.1:554/video", "roles": ["detect"]}
                        ]
                    },
                    "detect": {"width": 1920, "height": 1080},
                    "onvif": onvif,
                }
            },
        }
    )


def _make_onvif_camera(supports_fov: bool) -> MagicMock:
    """Mock an ONVIF camera, with or without FOV relative movement support."""
    onvif = MagicMock()
    onvif.update_xaddrs = AsyncMock()

    video_source = MagicMock()
    video_source.token = "video_source_1"

    profile = MagicMock()
    profile.token = "profile_1"
    profile.Name = "MainStream"
    ptz_config = MagicMock()
    ptz_config.token = "ptz_config_1"
    ptz_config.DefaultContinuousPanTiltVelocitySpace = "space"
    ptz_config.DefaultContinuousZoomVelocitySpace = "space"
    ptz_config.DefaultRelativeZoomTranslationSpace = None
    ptz_config.DefaultAbsoluteZoomPositionSpace = None
    ptz_config.DefaultRelativePanTiltTranslationSpace = (
        "space" if supports_fov else None
    )
    profile.PTZConfiguration = ptz_config

    media = MagicMock()
    media.GetProfiles = AsyncMock(return_value=[profile])
    media.GetVideoSources = AsyncMock(return_value=[video_source])
    onvif.create_media_service = AsyncMock(return_value=media)
    onvif.get_definition = MagicMock(return_value={"ptz": "definition"})

    ptz = MagicMock()
    ptz.create_type = MagicMock(side_effect=lambda name: MagicMock(request_type=name))
    ptz.GetPresets = AsyncMock(return_value=[])
    ptz.GetStatus = AsyncMock(return_value=MagicMock())

    if supports_fov:
        ptz.GetConfigurationOptions = AsyncMock(
            return_value=_AttrDict(
                Spaces=_AttrDict(
                    RelativePanTiltTranslationSpace=[
                        _AttrDict(
                            URI=FOV_URI,
                            XRange={"Min": -1.0, "Max": 1.0},
                            YRange={"Min": -1.0, "Max": 1.0},
                        )
                    ]
                )
            )
        )
    else:
        # the shape of a continuous-only camera: it does not implement the call
        ptz.GetConfigurationOptions = AsyncMock(side_effect=Exception("not supported"))

    onvif.create_ptz_service = AsyncMock(return_value=ptz)
    onvif.create_imaging_service = AsyncMock(side_effect=Exception("not supported"))
    return onvif


def _make_controller(supports_fov: bool = False, **continuous_move) -> OnvifController:
    """Build a controller without __init__, which would start a thread and a session."""
    config = _config(**continuous_move)
    controller = OnvifController.__new__(OnvifController)
    controller.config = config
    controller.cams = {
        CAMERA: {"onvif": _make_onvif_camera(supports_fov), "init": False}
    }
    controller.failed_cams = {}
    controller.camera_configs = {CAMERA: config.cameras[CAMERA]}
    controller.ptz_metrics = {CAMERA: PTZMetrics(autotracker_enabled=True)}
    return controller


def _initialized_controller(**continuous_move) -> OnvifController:
    """A controller already set up for an emulated camera, ready to move."""
    config = _config(movement_mode="continuous", **continuous_move)
    controller = OnvifController.__new__(OnvifController)
    controller.config = config
    controller.camera_configs = {CAMERA: config.cameras[CAMERA]}
    controller.failed_cams = {}

    ptz = MagicMock()
    ptz.ContinuousMove = AsyncMock()
    ptz.Stop = AsyncMock()
    ptz.GotoPreset = AsyncMock()

    move_request = MagicMock()
    move_request.ProfileToken = "profile_1"

    controller.cams = {
        CAMERA: {
            "init": True,
            "active": False,
            "ptz": ptz,
            "emulate_relative_move": True,
            "features": [
                "pt",
                "zoom",
                "pt-r-fov",
                "pt-r-fov-emulated",
                "zoom-a",
                "zoom-a-emulated",
            ],
            "move_request": move_request,
            "emulated_move_request": MagicMock(),
            "presets": {"home": "preset_1"},
        }
    }
    controller.ptz_metrics = {CAMERA: PTZMetrics(autotracker_enabled=True)}
    return controller


class TestScaledVelocity(unittest.TestCase):
    def test_axis_needing_full_duration_runs_at_full_speed(self) -> None:
        self.assertAlmostEqual(_scaled_velocity(0.5, 2.0, 2.0, 0.6, False, 0.1), 0.6)

    def test_shorter_axis_is_slowed_so_both_finish_together(self) -> None:
        # pan and tilt share one stop command, so the lesser axis cannot stop early
        self.assertAlmostEqual(_scaled_velocity(0.5, 1.0, 2.0, 0.6, False, 0.1), 0.3)

    def test_direction_follows_the_sign_of_the_request(self) -> None:
        self.assertAlmostEqual(_scaled_velocity(-0.5, 2.0, 2.0, 0.6, False, 0.1), -0.6)

    def test_invert_reverses_direction(self) -> None:
        self.assertAlmostEqual(_scaled_velocity(0.5, 2.0, 2.0, 0.6, True, 0.1), -0.6)
        self.assertAlmostEqual(_scaled_velocity(-0.5, 2.0, 2.0, 0.6, True, 0.1), 0.6)

    def test_velocity_below_the_motor_minimum_is_dropped(self) -> None:
        # commanding 0.05 on a motor that ignores it would silently do nothing
        self.assertEqual(_scaled_velocity(0.1, 0.1, 2.0, 0.6, False, 0.1), 0.0)

    def test_zero_duration_axis_does_not_move(self) -> None:
        self.assertEqual(_scaled_velocity(0.5, 0.0, 2.0, 0.6, False, 0.1), 0.0)
        self.assertEqual(_scaled_velocity(0.5, 1.0, 0.0, 0.6, False, 0.1), 0.0)


class TestEmulationDetection(unittest.IsolatedAsyncioTestCase):
    async def test_engages_for_a_camera_without_fov_support(self) -> None:
        controller = _make_controller(supports_fov=False)

        self.assertTrue(await controller._init_onvif(CAMERA))

        cam = controller.cams[CAMERA]
        self.assertTrue(cam["emulate_relative_move"])
        # advertised as pt-r-fov so the autotracker and the UI need no special case
        self.assertIn("pt-r-fov", cam["features"])
        self.assertIn("pt-r-fov-emulated", cam["features"])
        self.assertIn("emulated_move_request", cam)

    async def test_does_not_engage_for_a_camera_with_fov_support(self) -> None:
        controller = _make_controller(supports_fov=True)

        self.assertTrue(await controller._init_onvif(CAMERA))

        cam = controller.cams[CAMERA]
        self.assertFalse(cam["emulate_relative_move"])
        self.assertIn("pt-r-fov", cam["features"])
        self.assertNotIn("pt-r-fov-emulated", cam["features"])
        self.assertIn("relative_fov_range", cam)

    async def test_relative_mode_refuses_to_emulate(self) -> None:
        # the user pinned the native command, so the camera should be reported
        # unsupported rather than silently driven a different way
        controller = _make_controller(supports_fov=False, movement_mode="relative")

        self.assertTrue(await controller._init_onvif(CAMERA))

        cam = controller.cams[CAMERA]
        self.assertFalse(cam["emulate_relative_move"])
        self.assertNotIn("pt-r-fov", cam["features"])

    async def test_continuous_mode_overrides_a_camera_that_claims_fov_support(
        self,
    ) -> None:
        # firmware that advertises FOV RelativeMove but ignores it is common, so
        # the user must be able to force emulation
        controller = _make_controller(supports_fov=True, movement_mode="continuous")

        self.assertTrue(await controller._init_onvif(CAMERA))

        cam = controller.cams[CAMERA]
        self.assertTrue(cam["emulate_relative_move"])
        self.assertIn("pt-r-fov-emulated", cam["features"])

    async def test_zoom_ranges_are_emulated_so_zooming_stays_enabled(self) -> None:
        controller = _make_controller(supports_fov=False)

        await controller._init_onvif(CAMERA)

        cam = controller.cams[CAMERA]
        self.assertIn("zoom-a", cam["features"])
        self.assertIn("zoom-a-emulated", cam["features"])
        self.assertEqual(cam["absolute_zoom_range"]["XRange"], {"Min": 0.0, "Max": 1.0})


class TestEmulatedMove(unittest.IsolatedAsyncioTestCase):
    async def _move(self, controller: OnvifController, pan, tilt, zoom=0):
        """Run a move with sleeping stubbed out, returning the sleep durations."""
        with patch("frigate.ptz.onvif.asyncio.sleep", new=AsyncMock()) as sleep:
            await controller._move_relative(CAMERA, pan, tilt, zoom, 1)
        return [call.args[0] for call in sleep.await_args_list]

    async def test_move_duration_scales_with_requested_distance(self) -> None:
        controller = _initialized_controller(pan_fov_seconds=2.0, gain=1.0)

        sleeps = await self._move(controller, 0.5, 0)

        # 0.5 puts the object a quarter of a frame from centre, so at 2s per
        # full frame width the move takes half a second
        self.assertEqual(sleeps, [0.5])
        controller.cams[CAMERA]["ptz"].ContinuousMove.assert_awaited_once()

    async def test_edge_of_frame_moves_half_a_frame_width(self) -> None:
        # a request of 1.0 means the object is at the frame edge, which is half a
        # frame from centre. Treating it as a whole frame overshoots by double.
        controller = _initialized_controller(pan_fov_seconds=2.0, gain=1.0)

        sleeps = await self._move(controller, 1.0, 0)

        self.assertEqual(sleeps, [1.0])

    async def test_gain_damps_the_move(self) -> None:
        # dead reckoning with network latency overshoots, and overshoot on a
        # centering controller oscillates, so undershooting is deliberate
        controller = _initialized_controller(pan_fov_seconds=2.0, gain=0.5)

        sleeps = await self._move(controller, 0.5, 0)

        self.assertEqual(sleeps, [0.25])

    async def test_velocity_carries_the_configured_speed_and_direction(self) -> None:
        controller = _initialized_controller(
            pan_fov_seconds=1.0, tilt_fov_seconds=1.0, pan_speed=0.4, gain=1.0
        )

        await self._move(controller, -1.0, 0)

        request = controller.cams[CAMERA]["emulated_move_request"]
        self.assertAlmostEqual(request.Velocity["PanTilt"]["x"], -0.4)
        self.assertAlmostEqual(request.Velocity["PanTilt"]["y"], 0.0)

    async def test_pan_and_tilt_finish_together(self) -> None:
        controller = _initialized_controller(
            pan_fov_seconds=1.0,
            tilt_fov_seconds=1.0,
            pan_speed=0.8,
            tilt_speed=0.8,
            gain=1.0,
        )

        sleeps = await self._move(controller, 1.0, 0.5)

        # the move runs for as long as the larger axis needs
        self.assertEqual(sleeps, [0.5])
        request = controller.cams[CAMERA]["emulated_move_request"]
        self.assertAlmostEqual(request.Velocity["PanTilt"]["x"], 0.8)
        # tilt covers half the distance in the same time, so runs at half speed
        self.assertAlmostEqual(request.Velocity["PanTilt"]["y"], 0.4)

    async def test_move_too_small_to_actuate_is_skipped(self) -> None:
        # below this the ONVIF round trip, not motor travel, dominates
        controller = _initialized_controller(
            pan_fov_seconds=1.0, gain=1.0, min_move_seconds=0.2
        )

        sleeps = await self._move(controller, 0.05, 0)

        self.assertEqual(sleeps, [])
        controller.cams[CAMERA]["ptz"].ContinuousMove.assert_not_awaited()

    async def test_object_inside_the_dead_zone_is_left_alone(self) -> None:
        # dead reckoning cannot land exactly on centre, so without this the camera
        # corrects, overshoots, and corrects back forever around a still object
        controller = _initialized_controller(
            pan_fov_seconds=2.0, gain=1.0, min_move_seconds=0.0, dead_zone=0.15
        )

        # 0.2 puts the object a tenth of a frame from centre, inside the zone
        sleeps = await self._move(controller, 0.2, 0)

        self.assertEqual(sleeps, [])
        controller.cams[CAMERA]["ptz"].ContinuousMove.assert_not_awaited()

    async def test_object_outside_the_dead_zone_still_moves(self) -> None:
        controller = _initialized_controller(
            pan_fov_seconds=2.0, gain=1.0, min_move_seconds=0.0, dead_zone=0.15
        )

        # 0.4 is a fifth of a frame from centre, outside the zone
        sleeps = await self._move(controller, 0.4, 0)

        self.assertEqual(sleeps, [0.4])

    async def test_dead_zone_applies_per_axis(self) -> None:
        # a small pan should not be dragged along by a large tilt
        controller = _initialized_controller(
            pan_fov_seconds=2.0,
            tilt_fov_seconds=2.0,
            gain=1.0,
            min_move_seconds=0.0,
            dead_zone=0.15,
        )

        await self._move(controller, 0.2, 0.8)

        request = controller.cams[CAMERA]["emulated_move_request"]
        self.assertEqual(request.Velocity["PanTilt"]["x"], 0.0)
        self.assertNotEqual(request.Velocity["PanTilt"]["y"], 0.0)

    async def test_dead_zone_off_by_default(self) -> None:
        controller = _initialized_controller(
            pan_fov_seconds=2.0, gain=1.0, min_move_seconds=0.0
        )

        sleeps = await self._move(controller, 0.2, 0)

        self.assertEqual(sleeps, [0.2])

    async def test_zoomed_in_moves_are_shortened_by_the_magnification(self) -> None:
        # a narrower field of view means the motor crosses a frame sooner, so a
        # camera tuned zoomed out would otherwise overshoot by the zoom ratio
        controller = _initialized_controller(
            pan_fov_seconds=2.0, gain=1.0, zoom_magnification=3.0
        )
        controller.ptz_metrics[CAMERA].zoom_level.value = 1.0

        sleeps = await self._move(controller, 1.0, 0)

        # fully zoomed on a 3x lens, so a third of the wide angle duration
        self.assertAlmostEqual(sleeps[0], 1.0 / 3.0, places=4)

    async def test_partial_zoom_scales_proportionally(self) -> None:
        controller = _initialized_controller(
            pan_fov_seconds=2.0, gain=1.0, zoom_magnification=3.0
        )
        controller.ptz_metrics[CAMERA].zoom_level.value = 0.5

        sleeps = await self._move(controller, 1.0, 0)

        # halfway through a 3x range is 2x magnification
        self.assertAlmostEqual(sleeps[0], 0.5, places=4)

    async def test_no_correction_when_magnification_is_unset(self) -> None:
        controller = _initialized_controller(pan_fov_seconds=2.0, gain=1.0)
        controller.ptz_metrics[CAMERA].zoom_level.value = 1.0

        sleeps = await self._move(controller, 1.0, 0)

        self.assertEqual(sleeps, [1.0])

    async def test_ramp_time_is_added_to_every_move(self) -> None:
        # the motor spends the start of each move accelerating, so it must run
        # longer than the sustained speed alone would imply
        controller = _initialized_controller(
            pan_fov_seconds=2.0, gain=1.0, ramp_seconds=0.3
        )

        sleeps = await self._move(controller, 1.0, 0)

        self.assertAlmostEqual(sleeps[0], 1.0 + 0.3, places=4)

    async def test_ramp_time_does_not_revive_a_suppressed_move(self) -> None:
        # a move rejected as too small must stay rejected, not be padded up to
        # the minimum by the ramp correction
        controller = _initialized_controller(
            pan_fov_seconds=2.0,
            gain=1.0,
            ramp_seconds=0.3,
            min_move_seconds=0.2,
        )

        sleeps = await self._move(controller, 0.1, 0)

        self.assertEqual(sleeps, [])
        controller.cams[CAMERA]["ptz"].ContinuousMove.assert_not_awaited()

    async def test_ramp_time_is_still_capped(self) -> None:
        controller = _initialized_controller(
            pan_fov_seconds=2.0, gain=1.0, ramp_seconds=0.5, max_move_seconds=1.2
        )

        sleeps = await self._move(controller, 1.0, 0)

        self.assertEqual(sleeps, [1.2])

    async def test_move_duration_is_capped(self) -> None:
        controller = _initialized_controller(
            pan_fov_seconds=10.0, gain=1.0, max_move_seconds=1.5
        )

        sleeps = await self._move(controller, 1.0, 0)

        self.assertEqual(sleeps, [1.5])

    async def test_motors_are_stopped_after_the_move(self) -> None:
        controller = _initialized_controller(pan_fov_seconds=1.0, gain=1.0)

        await self._move(controller, 1.0, 0)

        stop = controller.cams[CAMERA]["ptz"].Stop
        self.assertGreaterEqual(stop.await_count, 1)
        # a full stop always runs last, in case a per-axis stop was ignored
        self.assertEqual(
            stop.await_args_list[-1].args[0],
            {"ProfileToken": "profile_1", "PanTilt": True, "Zoom": True},
        )

    async def test_pan_tilt_and_zoom_stop_independently(self) -> None:
        controller = _initialized_controller(
            pan_fov_seconds=1.0, zoom_range_seconds=4.0, gain=1.0
        )

        sleeps = await self._move(controller, 1.0, 0, zoom=0.5)

        # one move, with each axis stopped as its own timer expires:
        # pan 0.5s, zoom half the range at 4s for the full range = 2.0s
        controller.cams[CAMERA]["ptz"].ContinuousMove.assert_awaited_once()
        self.assertEqual(sleeps, [0.5, 1.5])
        stop_calls = [
            call.args[0] for call in controller.cams[CAMERA]["ptz"].Stop.await_args_list
        ]
        self.assertEqual(
            stop_calls[0], {"ProfileToken": "profile_1", "PanTilt": True, "Zoom": False}
        )
        self.assertEqual(
            stop_calls[1], {"ProfileToken": "profile_1", "PanTilt": False, "Zoom": True}
        )

    async def test_axes_move_in_turn_when_per_axis_stop_is_unavailable(self) -> None:
        controller = _initialized_controller(
            pan_fov_seconds=1.0,
            zoom_range_seconds=4.0,
            gain=1.0,
            per_axis_stop=False,
        )

        await self._move(controller, 1.0, 0, zoom=0.5)

        self.assertEqual(controller.cams[CAMERA]["ptz"].ContinuousMove.await_count, 2)

    async def test_camera_is_not_left_marked_active_after_a_failure(self) -> None:
        controller = _initialized_controller(pan_fov_seconds=1.0, gain=1.0)
        controller.cams[CAMERA]["ptz"].ContinuousMove = AsyncMock(
            side_effect=Exception("camera went away")
        )

        await self._move(controller, 1.0, 0)

        # a stuck active flag blocks every later move with "already performing an action"
        self.assertFalse(controller.cams[CAMERA]["active"])


class TestEmulatedMoveTiming(unittest.IsolatedAsyncioTestCase):
    """Cameras needing emulation commonly advertise the ONVIF MoveStatus
    capability but never leave IDLE, even mid-move. Emulated moves therefore time
    themselves rather than believing the camera."""

    async def _move(self, controller: OnvifController, pan, tilt, zoom=0):
        with patch("frigate.ptz.onvif.asyncio.sleep", new=AsyncMock()):
            await controller._move_relative(CAMERA, pan, tilt, zoom, 1)

    async def test_move_reports_its_own_start_and_stop(self) -> None:
        controller = _initialized_controller(pan_fov_seconds=1.0, gain=1.0)
        metrics = controller.ptz_metrics[CAMERA]
        metrics.frame_time.value = 1000.0

        await self._move(controller, 1.0, 0)

        self.assertEqual(metrics.start_time.value, 1000.0)
        self.assertEqual(metrics.stop_time.value, 1000.0)
        self.assertTrue(metrics.motor_stopped.is_set())

    async def test_a_failed_move_still_reports_stopped(self) -> None:
        # otherwise the autotracker waits forever for a move that never happened
        controller = _initialized_controller(pan_fov_seconds=1.0, gain=1.0)
        controller.cams[CAMERA]["ptz"].ContinuousMove = AsyncMock(
            side_effect=Exception("camera went away")
        )
        metrics = controller.ptz_metrics[CAMERA]
        metrics.frame_time.value = 1000.0

        await self._move(controller, 1.0, 0)

        self.assertTrue(metrics.motor_stopped.is_set())

    async def test_timing_is_not_recorded_when_autotracking_is_off(self) -> None:
        # nothing clears these for a manual move, so they must stay untouched
        config = _config(movement_mode="continuous")
        controller = _initialized_controller()
        controller.config = config
        controller.ptz_metrics[CAMERA] = PTZMetrics(autotracker_enabled=False)
        metrics = controller.ptz_metrics[CAMERA]
        metrics.frame_time.value = 1000.0

        await self._move(controller, 1.0, 0)

        self.assertEqual(metrics.start_time.value, 0)
        self.assertEqual(metrics.stop_time.value, 0)

    async def test_polled_status_does_not_end_an_emulated_move(self) -> None:
        # the camera says IDLE throughout, so acting on it would resume detection
        # while the motor is still turning
        controller = _initialized_controller()
        metrics = controller.ptz_metrics[CAMERA]
        metrics.motor_stopped.clear()

        status = MagicMock()
        status.MoveStatus.PanTilt = "IDLE"
        status.MoveStatus.Zoom = "IDLE"
        controller.cams[CAMERA]["ptz"].GetStatus = AsyncMock(return_value=status)
        controller.cams[CAMERA]["status_request"] = MagicMock()
        controller.status_locks = {CAMERA: asyncio.Lock()}

        await controller.get_camera_status(CAMERA)

        self.assertFalse(metrics.motor_stopped.is_set())


class TestEmulatedZoom(unittest.IsolatedAsyncioTestCase):
    async def test_absolute_zoom_travels_the_difference_from_the_tracked_level(
        self,
    ) -> None:
        controller = _initialized_controller(zoom_range_seconds=4.0, gain=1.0)
        controller.ptz_metrics[CAMERA].zoom_level.value = 0.25

        with patch("frigate.ptz.onvif.asyncio.sleep", new=AsyncMock()) as sleep:
            await controller._zoom_absolute(CAMERA, 0.75, 1)

        # 0.5 of the range at 4s for the full range
        self.assertEqual([call.args[0] for call in sleep.await_args_list], [2.0])
        request = controller.cams[CAMERA]["emulated_move_request"]
        self.assertGreater(request.Velocity["Zoom"]["x"], 0)
        self.assertAlmostEqual(controller.ptz_metrics[CAMERA].zoom_level.value, 0.75)

    async def test_zooming_out_reverses_the_motor(self) -> None:
        controller = _initialized_controller(zoom_range_seconds=4.0, gain=1.0)
        controller.ptz_metrics[CAMERA].zoom_level.value = 0.75

        with patch("frigate.ptz.onvif.asyncio.sleep", new=AsyncMock()):
            await controller._zoom_absolute(CAMERA, 0.25, 1)

        request = controller.cams[CAMERA]["emulated_move_request"]
        self.assertLess(request.Velocity["Zoom"]["x"], 0)
        self.assertAlmostEqual(controller.ptz_metrics[CAMERA].zoom_level.value, 0.25)

    async def test_tracked_zoom_level_stays_within_range(self) -> None:
        controller = _initialized_controller(zoom_range_seconds=1.0, gain=1.0)
        controller.ptz_metrics[CAMERA].zoom_level.value = 0.9

        with patch("frigate.ptz.onvif.asyncio.sleep", new=AsyncMock()):
            await controller._move_relative(CAMERA, 0, 0, 0.5, 1)

        self.assertEqual(controller.ptz_metrics[CAMERA].zoom_level.value, 1.0)

    async def test_returning_to_a_preset_resyncs_the_zoom_level(self) -> None:
        # dead reckoned zoom has no feedback, so the preset is the only fixed point
        controller = _initialized_controller(preset_zoom_level=0.2)
        controller.ptz_metrics[CAMERA].zoom_level.value = 0.85

        await controller._move_to_preset(CAMERA, "home")

        self.assertAlmostEqual(controller.ptz_metrics[CAMERA].zoom_level.value, 0.2)


if __name__ == "__main__":
    unittest.main()
