"""Tests for autotracker state that must survive runtime config changes.

Regression coverage for a family of bugs where per-camera autotracker state was
built once at startup and never revisited. A camera that is added or enabled
after startup, or has autotracking enabled from the UI, would either raise a
KeyError on the autotracker thread or silently keep the wrong state:

- autotracker_init only got an entry for cameras enabled when PtzAutoTracker was
  constructed, so runtime-enabled cameras raised KeyError on lookup.
- ptz_metrics autotracker_enabled is what the camera processes read, but nothing
  updated it when autotracking was enabled through a config save, so it stayed
  False and the tracker never built a motion estimator.
"""

import unittest
from unittest.mock import AsyncMock, MagicMock

import numpy as np

from frigate.camera import PTZMetrics
from frigate.config import FrigateConfig, ZoomingModeEnum
from frigate.ptz.autotrack import ContinuousMoveCalibrator, PtzAutoTracker

CAMERA = "ptz_cam"


def _config(autotracking_enabled: bool) -> FrigateConfig:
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
                    "zones": {"zone": {"coordinates": "0,0,1,0,1,1,0,1"}},
                    "onvif": {
                        "host": "10.0.0.1",
                        "autotracking": {
                            "enabled": autotracking_enabled,
                            "required_zones": ["zone"],
                        },
                    },
                }
            },
        }
    )


def _make_tracker(autotracking_enabled: bool = True) -> PtzAutoTracker:
    """Build a PtzAutoTracker without invoking __init__, which would try to set up
    onvif over the network. Only the config/metrics state is relevant here."""
    tracker = PtzAutoTracker.__new__(PtzAutoTracker)
    tracker.config = _config(autotracking_enabled)
    tracker.ptz_metrics = {CAMERA: PTZMetrics(autotracker_enabled=False)}
    tracker.onvif = MagicMock()
    tracker.config_subscriber = MagicMock()
    tracker.autotracker_init = {}
    tracker.calibrating = {}
    tracker.tracked_object = {}
    return tracker


class TestAutotrackerInitGuards(unittest.IsolatedAsyncioTestCase):
    async def test_camera_maintenance_returns_early_when_not_initialized(self) -> None:
        # a camera enabled at runtime has no autotracker_init entry, which used to
        # raise KeyError and kill the autotracker thread for every camera
        tracker = _make_tracker()
        self.assertNotIn(CAMERA, tracker.autotracker_init)

        await tracker.camera_maintenance(CAMERA)

        tracker.onvif.get_camera_status.assert_not_called()

    async def test_camera_maintenance_returns_early_when_init_incomplete(self) -> None:
        # autotracker_init is seeded False for enabled cameras before setup runs
        tracker = _make_tracker()
        tracker.autotracker_init[CAMERA] = False

        await tracker.camera_maintenance(CAMERA)

        tracker.onvif.get_camera_status.assert_not_called()


class TestAutotrackerMetricSync(unittest.TestCase):
    def test_metric_follows_config_when_enabled_by_update(self) -> None:
        # autotracking enabled via a config save: the metric was seeded False when
        # the camera was added and nothing else updates it
        tracker = _make_tracker(autotracking_enabled=True)
        metrics = tracker.ptz_metrics[CAMERA]
        self.assertFalse(metrics.autotracker_enabled.value)

        tracker.config_subscriber.check_for_updates.return_value = {"onvif": [CAMERA]}
        tracker.check_for_updates()

        self.assertTrue(metrics.autotracker_enabled.value)

    def test_metric_follows_config_when_disabled_by_update(self) -> None:
        tracker = _make_tracker(autotracking_enabled=False)
        metrics = tracker.ptz_metrics[CAMERA]
        metrics.autotracker_enabled.value = True

        tracker.config_subscriber.check_for_updates.return_value = {
            "autotracking": [CAMERA]
        }
        tracker.check_for_updates()

        self.assertFalse(metrics.autotracker_enabled.value)

    def test_metric_sync_skips_camera_without_metrics(self) -> None:
        # `add` reaches the maintainer and the autotracker on separate threads with
        # no ordering guarantee, so the metrics may not exist yet
        tracker = _make_tracker()
        tracker.ptz_metrics = {}
        tracker.config_subscriber.check_for_updates.return_value = {"add": [CAMERA]}

        tracker.check_for_updates()

    def test_metric_sync_skips_unknown_camera(self) -> None:
        tracker = _make_tracker()
        tracker.config_subscriber.check_for_updates.return_value = {
            "add": ["not_in_config"]
        }

        tracker.check_for_updates()


if __name__ == "__main__":
    unittest.main()


def _search_tracker(**search_options) -> PtzAutoTracker:
    """A tracker whose object has just been lost, ready to search for it."""
    config = FrigateConfig(
        **{
            "mqtt": {"enabled": False},
            "cameras": {
                CAMERA: {
                    "ffmpeg": {
                        "inputs": [
                            {"path": "rtsp://10.0.0.1:554/video", "roles": ["detect"]}
                        ]
                    },
                    "detect": {"width": 1000, "height": 1000},
                    "zones": {"zone": {"coordinates": "0,0,1,0,1,1,0,1"}},
                    "onvif": {
                        "host": "10.0.0.1",
                        "autotracking": {
                            "enabled": True,
                            "required_zones": ["zone"],
                            "search_on_loss": {"enabled": True, **search_options},
                        },
                    },
                }
            },
        }
    )

    tracker = PtzAutoTracker.__new__(PtzAutoTracker)
    tracker.config = config
    tracker.ptz_metrics = {CAMERA: PTZMetrics(autotracker_enabled=True)}
    tracker.ptz_metrics[CAMERA].frame_time.value = 1000.0
    tracker.ptz_metrics[CAMERA].motor_stopped.set()
    tracker.onvif = MagicMock()
    tracker.onvif._move_relative = AsyncMock()
    tracker.onvif._zoom_absolute = AsyncMock()
    tracker.onvif.get_camera_status = AsyncMock()
    tracker.onvif.cams = {CAMERA: {"features": ["pt", "pt-r-fov", "zoom-a"]}}
    tracker.tracked_object = {CAMERA: None}
    tracker.search_issued = {CAMERA: False}
    # last seen against the right hand edge, travelling right and slightly up
    tracker.tracked_object_history = {
        CAMERA: [
            {
                "frame_time": 999.5,
                "box": (960, 400, 1000, 600),
                "estimate_velocity": np.array([[20.0, -5.0], [20.0, -5.0]]),
            }
        ]
    }
    return tracker


class TestSearchAfterLoss(unittest.IsolatedAsyncioTestCase):
    """A PTZ that cannot keep up loses fast objects off the edge of the frame.
    Stopping there points the camera at the one place the object is not."""

    def _search_config(self, tracker):
        return tracker.config.cameras[CAMERA].onvif.autotracking

    async def test_continues_in_the_direction_of_travel(self) -> None:
        tracker = _search_tracker()

        await tracker._search_for_lost_object(CAMERA, self._search_config(tracker))

        tracker.onvif._move_relative.assert_awaited_once()
        _, pan, tilt, zoom, _ = tracker.onvif._move_relative.await_args.args
        # travelling right and up, so keep panning right and tilting up
        self.assertGreater(pan, 0)
        self.assertGreater(tilt, 0)
        self.assertEqual(zoom, 0)

    async def test_disabled_by_default(self) -> None:
        tracker = _search_tracker()
        tracker.config.cameras[CAMERA].onvif.autotracking.search_on_loss.enabled = False

        await tracker._search_for_lost_object(CAMERA, self._search_config(tracker))

        tracker.onvif._move_relative.assert_not_awaited()

    async def test_does_not_search_while_still_tracking(self) -> None:
        tracker = _search_tracker()
        tracker.tracked_object[CAMERA] = MagicMock()

        await tracker._search_for_lost_object(CAMERA, self._search_config(tracker))

        tracker.onvif._move_relative.assert_not_awaited()

    async def test_ignores_an_object_lost_mid_frame(self) -> None:
        # nothing left the frame, so the detector simply missed it and the camera
        # is already pointed at the best guess of where it is
        tracker = _search_tracker()
        tracker.tracked_object_history[CAMERA][0]["box"] = (400, 400, 600, 600)

        await tracker._search_for_lost_object(CAMERA, self._search_config(tracker))

        tracker.onvif._move_relative.assert_not_awaited()

    async def test_ignores_a_stale_loss(self) -> None:
        # an old heading says nothing about where the object is now
        tracker = _search_tracker(duration=1.0)
        tracker.tracked_object_history[CAMERA][0]["frame_time"] = 900.0

        await tracker._search_for_lost_object(CAMERA, self._search_config(tracker))

        tracker.onvif._move_relative.assert_not_awaited()

    async def test_ignores_an_object_that_was_not_moving(self) -> None:
        tracker = _search_tracker()
        tracker.tracked_object_history[CAMERA][0]["estimate_velocity"] = np.zeros(
            (2, 2)
        )

        await tracker._search_for_lost_object(CAMERA, self._search_config(tracker))

        tracker.onvif._move_relative.assert_not_awaited()

    async def test_searches_only_once_per_lost_object(self) -> None:
        # otherwise it sweeps away from the scene indefinitely
        tracker = _search_tracker()

        await tracker._search_for_lost_object(CAMERA, self._search_config(tracker))
        await tracker._search_for_lost_object(CAMERA, self._search_config(tracker))

        self.assertEqual(tracker.onvif._move_relative.await_count, 1)

    async def test_zooms_out_before_panning_when_zooming_is_on(self) -> None:
        tracker = _search_tracker()
        tracker.config.cameras[
            CAMERA
        ].onvif.autotracking.zooming = ZoomingModeEnum.absolute

        await tracker._search_for_lost_object(CAMERA, self._search_config(tracker))

        tracker.onvif._zoom_absolute.assert_awaited_once()
        self.assertEqual(tracker.onvif._zoom_absolute.await_args.args[1], 0)

    async def test_does_not_zoom_when_zooming_is_disabled(self) -> None:
        tracker = _search_tracker()

        await tracker._search_for_lost_object(CAMERA, self._search_config(tracker))

        tracker.onvif._zoom_absolute.assert_not_awaited()
        tracker.onvif._move_relative.assert_awaited_once()


def _sweep_tracker(**sweep_options) -> PtzAutoTracker:
    """A tracker whose directional search has already failed, ready to sweep."""
    tracker = _search_tracker()
    sweep = tracker.config.cameras[CAMERA].onvif.autotracking.search_on_loss.sweep
    sweep.enabled = True
    for key, value in sweep_options.items():
        setattr(sweep, key, value)
    # the directional attempt is a better guess and always goes first
    tracker.search_issued[CAMERA] = True
    tracker.sweep_state = {}
    return tracker


class TestSweepAfterLoss(unittest.IsolatedAsyncioTestCase):
    """The last resort once continuing in the object's direction has not worked.

    Detection is suppressed while the PTZ moves, so the sweep steps and pauses
    rather than panning continuously past the object.
    """

    def _config(self, tracker):
        return tracker.config.cameras[CAMERA].onvif.autotracking

    async def test_disabled_by_default(self) -> None:
        tracker = _search_tracker()
        tracker.search_issued[CAMERA] = True
        tracker.sweep_state = {}

        self.assertFalse(
            await tracker._sweep_for_lost_object(CAMERA, self._config(tracker))
        )
        tracker.onvif._move_relative.assert_not_awaited()

    async def test_waits_for_the_directional_search_to_be_tried_first(self) -> None:
        tracker = _sweep_tracker()
        tracker.search_issued[CAMERA] = False

        self.assertFalse(
            await tracker._sweep_for_lost_object(CAMERA, self._config(tracker))
        )
        self.assertNotIn(CAMERA, tracker.sweep_state)

    async def test_first_call_starts_the_sweep_without_moving(self) -> None:
        # the pause has to elapse before the first step, so detection gets a
        # window on the view the directional search left the camera pointing at
        tracker = _sweep_tracker(pause=2.0)

        self.assertTrue(
            await tracker._sweep_for_lost_object(CAMERA, self._config(tracker))
        )

        tracker.onvif._move_relative.assert_not_awaited()
        self.assertEqual(tracker.sweep_state[CAMERA]["taken"], 0)

    async def test_direction_follows_the_object(self) -> None:
        tracker = _sweep_tracker()
        tracker.tracked_object_history[CAMERA][0]["estimate_velocity"] = np.array(
            [[-20.0, 0.0], [-20.0, 0.0]]
        )

        await tracker._sweep_for_lost_object(CAMERA, self._config(tracker))

        self.assertEqual(tracker.sweep_state[CAMERA]["direction"], -1.0)

    async def test_steps_once_the_pause_has_elapsed(self) -> None:
        tracker = _sweep_tracker(pause=2.0, step_distance=0.5)
        await tracker._sweep_for_lost_object(CAMERA, self._config(tracker))

        tracker.ptz_metrics[CAMERA].frame_time.value += 2.0
        await tracker._sweep_for_lost_object(CAMERA, self._config(tracker))

        tracker.onvif._move_relative.assert_awaited_once()
        _, pan, tilt, _, _ = tracker.onvif._move_relative.await_args.args
        self.assertAlmostEqual(pan, 0.5)
        self.assertEqual(tilt, 0)

    async def test_pause_is_timed_from_when_the_camera_stops(self) -> None:
        # The move blocks while it runs, so timing the pause from before it would
        # leave only the remainder for detection. A step slower than the pause
        # would then leave no still time at all and the sweep would scan blind.
        tracker = _sweep_tracker(pause=2.0)
        metrics = tracker.ptz_metrics[CAMERA]
        await tracker._sweep_for_lost_object(CAMERA, self._config(tracker))

        metrics.frame_time.value += 2.0

        async def slow_move(*_args, **_kwargs):
            # a step that takes longer than the whole pause
            metrics.frame_time.value += 3.0

        tracker.onvif._move_relative = AsyncMock(side_effect=slow_move)
        await tracker._sweep_for_lost_object(CAMERA, self._config(tracker))

        # the next step is due a full pause after the camera came to rest
        self.assertAlmostEqual(
            tracker.sweep_state[CAMERA]["next_at"], metrics.frame_time.value + 2.0
        )

    async def test_does_not_stack_a_step_on_a_move_still_running(self) -> None:
        tracker = _sweep_tracker(pause=2.0)
        await tracker._sweep_for_lost_object(CAMERA, self._config(tracker))

        tracker.ptz_metrics[CAMERA].frame_time.value += 2.0
        tracker.ptz_metrics[CAMERA].motor_stopped.clear()
        await tracker._sweep_for_lost_object(CAMERA, self._config(tracker))

        tracker.onvif._move_relative.assert_not_awaited()

    async def test_stops_after_the_configured_number_of_steps(self) -> None:
        tracker = _sweep_tracker(steps=3, pause=1.0)
        config = self._config(tracker)

        for _ in range(10):
            tracker.ptz_metrics[CAMERA].frame_time.value += 1.0
            await tracker._sweep_for_lost_object(CAMERA, config)

        self.assertEqual(tracker.onvif._move_relative.await_count, 3)

    async def test_finished_sweep_lets_the_preset_return_happen(self) -> None:
        tracker = _sweep_tracker(steps=1, pause=1.0)
        config = self._config(tracker)

        for _ in range(4):
            tracker.ptz_metrics[CAMERA].frame_time.value += 1.0
            in_progress = await tracker._sweep_for_lost_object(CAMERA, config)

        # once done it must stop claiming the camera, or it would block the
        # return to preset forever
        self.assertFalse(in_progress)

    async def test_finding_the_object_ends_the_sweep(self) -> None:
        tracker = _sweep_tracker(steps=8, pause=1.0)
        config = self._config(tracker)
        tracker.ptz_metrics[CAMERA].frame_time.value += 1.0
        await tracker._sweep_for_lost_object(CAMERA, config)

        tracker.tracked_object[CAMERA] = MagicMock()

        self.assertFalse(await tracker._sweep_for_lost_object(CAMERA, config))
        self.assertNotIn(CAMERA, tracker.sweep_state)


class TestContinuousMoveCalibrator(unittest.TestCase):
    """Learns a dead reckoned camera's timings from the moves it makes.

    The guards matter more than the fit: a measurement taken while something
    large moves through the shot can be confidently wrong, and the result is
    written back to the user's config.
    """

    def _perfect_samples(self, calibrator, fov=2.0, ramp=0.3, count=12):
        # observed = (duration - ramp) / fov
        for i in range(count):
            duration = 0.4 + i * 0.1
            calibrator.add(duration, (duration - ramp) / fov)

    def test_recovers_the_rate_and_the_ramp(self) -> None:
        c = ContinuousMoveCalibrator()
        self._perfect_samples(c, fov=2.0, ramp=0.3)

        fov, ramp = c.fit()

        self.assertAlmostEqual(fov, 2.0, places=2)
        self.assertAlmostEqual(ramp, 0.3, places=2)

    def test_refuses_a_fit_from_too_few_moves(self) -> None:
        c = ContinuousMoveCalibrator()
        self._perfect_samples(c, count=3)

        self.assertIsNone(c.fit())

    def test_refuses_a_fit_without_a_spread_of_durations(self) -> None:
        # all the same size: slope and intercept trade off freely and the ramp
        # is whatever the noise says
        c = ContinuousMoveCalibrator()
        for _ in range(12):
            c.add(1.0, 0.35)

        self.assertIsNone(c.fit())

    def test_refuses_a_fit_when_the_samples_disagree(self) -> None:
        # what a busy scene looks like: observations unrelated to the command
        c = ContinuousMoveCalibrator()
        noise = [0.4, 0.05, 0.9, 0.1, 0.7, 0.02, 0.5, 0.95, 0.3, 0.15, 0.8, 0.25]
        for i, observed in enumerate(noise):
            c.add(0.4 + i * 0.1, observed)

        self.assertIsNone(c.fit())

    def test_refuses_a_fit_when_travel_shrinks_with_duration(self) -> None:
        c = ContinuousMoveCalibrator()
        for i in range(12):
            c.add(0.4 + i * 0.1, 0.8 - i * 0.05)

        self.assertIsNone(c.fit())

    def test_never_reports_a_negative_ramp(self) -> None:
        # a camera cannot start moving before it is told to
        c = ContinuousMoveCalibrator()
        for i in range(12):
            duration = 0.4 + i * 0.1
            c.add(duration, (duration + 0.5) / 2.0)

        fov, ramp = c.fit()
        self.assertGreaterEqual(ramp, 0.0)

    def test_ignores_moves_that_went_nowhere(self) -> None:
        c = ContinuousMoveCalibrator()
        self._perfect_samples(c)
        before = len(c.samples)

        c.add(0.5, 0.0)
        c.add(0.0, 0.3)

        self.assertEqual(len(c.samples), before)

    def test_keeps_only_the_most_recent_samples(self) -> None:
        # the camera's behaviour can change, e.g. if speeds are retuned
        c = ContinuousMoveCalibrator(limit=10)
        self._perfect_samples(c, count=30)

        self.assertEqual(len(c.samples), 10)
