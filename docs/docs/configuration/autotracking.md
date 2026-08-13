---
id: autotracking
title: Camera Autotracking
---

import ConfigTabs from "@site/src/components/ConfigTabs";
import TabItem from "@theme/TabItem";
import NavPath from "@site/src/components/NavPath";
import FaqItem from "@site/src/components/FaqItem";

An ONVIF-capable, PTZ (pan-tilt-zoom) camera that supports relative movement within the field of view (FOV) can be configured to automatically track moving objects and keep them in the center of the frame.

![Autotracking example with zooming](/img/frigate-autotracking-example.gif)

## Autotracking behavior

Once Frigate determines that an object is not a false positive and has entered one of the required zones, the autotracker will move the PTZ camera to keep the object centered in the frame until the object either moves out of the frame, the PTZ is not capable of any more movement, or Frigate loses track of it.

Upon loss of tracking, Frigate will scan the region of the lost object for `timeout` seconds. If an object of the same type is found in that region, Frigate will autotrack that new object.

When tracking has ended, Frigate will return to the camera firmware's PTZ preset specified by the `return_preset` configuration entry.

## Checking ONVIF camera support

Frigate autotracking functions with PTZ cameras capable of relative movement within the field of view (as specified in the [ONVIF spec](https://www.onvif.org/specs/srv/ptz/ONVIF-PTZ-Service-Spec-v1712.pdf) as `RelativePanTiltTranslationSpace` having a `TranslationSpaceFov` entry).

Many cheaper or older PTZs may not support this standard. Cameras that only support ONVIF `ContinuousMove` can still autotrack, but they require extra configuration and manual tuning. See [Cameras without FOV RelativeMove](#cameras-without-fov-relativemove) below. Frigate will report an error message in the log and disable autotracking if your PTZ supports neither method.

The FeatureList on the [ONVIF Conformant Products Database](https://www.onvif.org/conformant-products/) can provide a starting point to determine a camera's compatibility with Frigate's autotracking. Look to see if a camera lists `PTZRelative`, `PTZRelativePanTilt` and/or `PTZRelativeZoom`. These features allow autotracking to work without any tuning, but some cameras still fail to respond even if they claim support.

A growing list of cameras and brands that have been reported by users to work with Frigate's autotracking can be found [here](cameras.md).

## Configuration

First, set up a PTZ preset in your camera's firmware and give it a name. If you're unsure how to do this, consult the documentation for your camera manufacturer's firmware. Some tutorials for common brands: [Amcrest](https://www.youtube.com/watch?v=lJlE9-krmrM), [Reolink](https://www.youtube.com/watch?v=VAnxHUY5i5w), [Dahua](https://www.youtube.com/watch?v=7sNbc5U-k54).

Configure the ONVIF connection and autotracking parameters for your camera. Specify the object types to track, a required zone the object must enter to begin autotracking, and the camera preset name you configured in your camera's firmware to return to when tracking has ended. Optionally, specify a delay in seconds before Frigate returns the camera to the preset.

An [ONVIF connection](cameras.md) is required for autotracking to function. Also, a [motion mask](masks.md) over your camera's timestamp and any overlay text is recommended to ensure they are completely excluded from scene change calculations when the camera is moving.

Note that `autotracking` is disabled by default but can be enabled in the configuration or by MQTT.

<ConfigTabs>
<TabItem value="ui">

Navigate to <NavPath path="Settings > Camera configuration > ONVIF" /> for the desired camera.

**ONVIF Connection**

| Field                  | Description                                                                                                                                                 |
| ---------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **ONVIF host**         | Host of the camera being connected to. HTTP is assumed by default; prefix with `https://` for HTTPS.                                                        |
| **ONVIF port**         | ONVIF port for device (default: 8000)                                                                                                                       |
| **ONVIF username**     | Username for login. Some devices require admin to access ONVIF.                                                                                             |
| **ONVIF password**     | Password for login                                                                                                                                          |
| **Disable TLS verify** | Skip TLS verification and disable digest auth for ONVIF (default: false)                                                                                    |
| **ONVIF profile**      | ONVIF media profile to use for PTZ control, matched by token or name. If not set, the first profile with valid PTZ configuration is selected automatically. |

**Autotracking**

| Field                   | Description                                                                                                                          |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| **Enable Autotracking** | Enable or disable object autotracking (default: false)                                                                               |
| **Calibrate on start**  | Calibrate the camera on startup by measuring PTZ motor speed (default: false)                                                        |
| **Zoom mode**           | Zoom mode during autotracking: `disabled`, `absolute`, or `relative` (default: disabled)                                             |
| **Zoom Factor**         | Controls zoom behavior on tracked objects, between 0.1 and 0.75. Lower keeps more scene visible; higher zooms in more (default: 0.3) |
| **Tracked objects**     | List of object types to track (default: person)                                                                                      |
| **Required Zones**      | Zones an object must enter to begin autotracking                                                                                     |
| **Return Preset**       | Name of ONVIF preset in camera firmware to return to when tracking ends (default: home)                                              |
| **Return timeout**      | Seconds to delay before returning to preset (default: 10)                                                                            |
| **Search after losing an object** | Keep panning in the object's last known direction when it is lost at the edge of the frame (default: false)               |

Cameras without FOV RelativeMove also gain **Movement mode** and **Continuous move tuning** in the same ONVIF section, under **Advanced**. See [Cameras without FOV RelativeMove](#cameras-without-fov-relativemove).

</TabItem>
<TabItem value="yaml">

```yaml
cameras:
  ptzcamera:
    ...
    onvif:
      # Required: host of the camera being connected to.
      # NOTE: HTTP is assumed by default; HTTPS is supported if you specify the scheme, ex: "https://0.0.0.0".
      host: 0.0.0.0
      # Optional: ONVIF port for device (default: shown below).
      port: 8000
      # Optional: username for login.
      # NOTE: Some devices require admin to access ONVIF.
      user: admin
      # Optional: password for login.
      password: admin
      # Optional: Skip TLS verification from the ONVIF server (default: shown below)
      tls_insecure: False
      # Optional: ONVIF media profile to use for PTZ control, matched by token or name. (default: shown below)
      # If not set, the first profile with valid PTZ configuration is selected automatically.
      # Use this when your camera has multiple ONVIF profiles and you need to select a specific one.
      profile: None
      # Optional: PTZ camera object autotracking. Keeps a moving object in
      # the center of the frame by automatically moving the PTZ camera.
      autotracking:
        # Optional: enable/disable object autotracking. (default: shown below)
        enabled: False
        # Optional: calibrate the camera on startup (default: shown below)
        # A calibration will move the PTZ in increments and measure the time it takes to move.
        # The results are used to help estimate the position of tracked objects after a camera move.
        # Frigate will update your config file automatically after a calibration with
        # a "movement_weights" entry for the camera. You should then set calibrate_on_startup to False.
        calibrate_on_startup: False
        # Optional: the mode to use for zooming in/out on objects during autotracking. (default: shown below)
        # Available options are: disabled, absolute, and relative
        #   disabled - don't zoom in/out on autotracked objects, use pan/tilt only
        #   absolute - use absolute zooming (supported by most PTZ capable cameras)
        #   relative - use relative zooming (not supported on all PTZs, but makes concurrent pan/tilt/zoom movements)
        zooming: disabled
        # Optional: A value to change the behavior of zooming on autotracked objects. (default: shown below)
        # A lower value will keep more of the scene in view around a tracked object.
        # A higher value will zoom in more on a tracked object, but Frigate may lose tracking more quickly.
        # The value should be between 0.1 and 0.75
        zoom_factor: 0.3
        # Optional: list of objects to track from labelmap.txt (default: shown below)
        track:
          - person
        # Required: Begin automatically tracking an object when it enters any of the listed zones.
        required_zones:
          - zone_name
        # Required: Name of ONVIF preset in camera's firmware to return to when tracking is over. (default: shown below)
        return_preset: home
        # Optional: Seconds to delay before returning to preset. (default: shown below)
        timeout: 10
        # Optional: Values generated automatically by a camera calibration. Do not modify these manually. (default: shown below)
        movement_weights: []
```

</TabItem>
</ConfigTabs>

## Calibration

PTZ motors operate at different speeds. Performing a calibration will direct Frigate to measure this speed over a variety of movements and use those measurements to better predict the amount of movement necessary to keep autotracked objects in the center of the frame.

Calibration is optional, but will greatly assist Frigate in autotracking objects that move across the camera's field of view more quickly.

To begin calibration, set `calibrate_on_startup` for your camera to `True` and restart Frigate. Frigate will then make a series of small and large movements with your camera. Don't move the PTZ manually while calibration is in progress. Once complete, camera motion will stop and your config file will be automatically updated with a `movement_weights` parameter to be used in movement calculations. You should not modify this parameter manually.

After calibration has ended, your PTZ will be moved to the preset specified by `return_preset`.

:::note

Frigate's web UI and all other cameras will be unresponsive while calibration is in progress. This is expected and normal to avoid excessive network traffic or CPU usage during calibration. Calibration for most PTZs will take about two minutes. The Frigate log will show calibration progress and any errors.

:::

At this point, Frigate will be running and will continue to refine and update the `movement_weights` parameter in your config automatically as the PTZ moves during autotracking and more measurements are obtained.

Before restarting Frigate, you should set `calibrate_on_startup` in your config file to `False`, otherwise your refined `movement_weights` will be overwritten and calibration will occur when starting again.

You can recalibrate at any time by removing the `movement_weights` parameter, setting `calibrate_on_startup` to `True`, and then restarting Frigate. You may need to recalibrate or remove `movement_weights` from your config altogether if autotracking is erratic. If you change your `return_preset` in any way or if you change your camera's detect `fps` value, a recalibration is also recommended.

If you initially calibrate with zooming disabled and then enable zooming at a later point, you should also recalibrate.

## Cameras without FOV RelativeMove

Some PTZs implement no positional move command at all. They accept only ONVIF `ContinuousMove`, which starts the motor at a velocity and runs until it is told to stop, and their `GetStatus` reports no position. Most Reolink PTZs behave this way.

For these cameras Frigate can emulate a relative move by running the motor at a known velocity for a calculated duration. Because nothing reports where the camera actually ended up, this is dead reckoning, and it is only as accurate as the timing values you give it. Expect it to be less precise than a camera with native FOV RelativeMove support.

Your camera must still report the ONVIF `MoveStatus` parameter. Frigate has no way to tell when a move has finished without it.

### Measuring your camera's movement

The one value that cannot be guessed is how long your camera takes to pan across one full frame width. A script is included to measure it by moving the camera and comparing video frames from before and after each move:

```bash
python3 testing-scripts/ptz_continuous_tune.py \
  --host 192.168.1.100 --user frigate --password your_password \
  --stream rtsp://frigate:your_password@192.168.1.100:554/h264Preview_01_sub \
  --preset home
```

Point the camera at a static, well lit scene with plenty of detail first. Blank walls and moving subjects both produce unusable measurements. Stop any other software that controls the camera while the script runs, including any other Frigate instance.

The script reports what your camera supports, checks whether `MoveStatus` changes during a move, and prints a configuration block you can copy into your config.

### Configuration

```yaml
cameras:
  your_camera:
    onvif:
      host: 192.168.1.100
      user: frigate
      password: your_password
      # emulate relative movement with timed continuous moves
      movement_mode: continuous
      continuous_move:
        # velocities the measurements below were taken at
        pan_speed: 0.5
        tilt_speed: 0.5
        # seconds of movement needed to travel one full frame, from the script
        pan_fov_seconds: 1.2
        tilt_fov_seconds: 0.9
        # reverse an axis if the camera moves the wrong way
        invert_pan: false
        invert_tilt: false
      autotracking:
        enabled: true
        track:
          - person
        required_zones:
          - driveway
        return_preset: home
```

`movement_mode` defaults to `auto`, which uses your camera's own FOV RelativeMove when it has it and falls back to timed continuous moves when it does not. Set it to `continuous` to force emulation on a camera whose firmware claims FOV RelativeMove support but does not honor it, or to `relative` to disable emulation entirely.

Calibration works normally on these cameras and is still recommended. It measures the real round trip time and travel rate of your emulated moves, which Frigate uses to predict where an object will be once a move completes.

### Automatic calibration

Frigate can measure these values itself. Set `calibrate_on_startup: true` and it makes a series of moves at startup, comparing video frames before and after each one to see how far the view actually shifted. The measurement costs nothing extra: it is the same camera displacement the motion estimator already computes to carry tracked objects across a move.

Calibration continues during normal running. Every real tracking move is another sample, so the timings keep improving as the camera is used, and adapt if you change speeds later.

Values are written back to your config only when the fit is trustworthy: enough moves, spanning a range of sizes, that agree with one another. A camera watching a busy scene produces measurements that look confident but are wrong, so Frigate would rather keep your existing values than replace them with noise. When it does update them it says so in the log.

Only single-axis moves are used. With pan and tilt running together the observed shift cannot be attributed to either one.

You can still measure by hand with `testing-scripts/ptz_continuous_tune.py`, which is useful for a first look at an unknown camera or to check what Frigate has settled on.

### Tuning

`pan_fov_seconds` and `tilt_fov_seconds` are the time to move the view by **one full frame**, which is what the tuning script measures. Note that an object at the very edge of the frame is only half a frame from the centre, so a move to centre it takes half that time. Frigate accounts for this; you do not need to.

If the camera consistently travels too far, your `*_fov_seconds` values are too high: the camera is faster than they claim. Halve them if it overshoots by roughly double. If it consistently falls short, raise them.

If it lands in about the right place but then hunts back and forth around a stationary object, set a `dead_zone`. Dead reckoning cannot land exactly on the centre, so without one the camera corrects, overshoots slightly, and corrects back indefinitely. A `dead_zone` of `0.15` lets the object sit anywhere in the middle 30% of the frame before the camera moves at all, which is usually enough to settle it. It applies to each axis separately.

`gain` is the other lever on hunting: it scales every move duration, and the default of `0.8` deliberately undershoots so tracking converges. Lower it if a dead zone alone does not settle things, at the cost of taking more moves to catch a fast object.

:::note

Measure the timing values with the camera at the zoom level your `return_preset` uses. Zooming in narrows the field of view, so the same movement covers proportionally more of the frame. Set `zoom_magnification` to your camera's optical zoom ratio and Frigate corrects for this automatically; leave it at `1.0` and a camera tuned while zoomed out will overshoot by roughly the zoom ratio once zoomed in.

:::

If the camera barely moves for small corrections, your motor is likely ignoring low velocities. Raise `min_velocity`, or raise `pan_speed` and `tilt_speed` and re-measure.

If small corrections are skipped entirely, lower `min_move_seconds`. Moves shorter than this are dropped because the ONVIF round trip, rather than motor travel, would dominate them.

`max_move_seconds` caps any single move, limiting how far the camera can swing from one bad detection.

### Zooming

Cameras in this mode usually have no absolute zoom position either, so the zoom level is dead reckoned the same way, using `zoom_range_seconds`. It has no feedback to correct drift, so Frigate resets its estimate to `preset_zoom_level` every time the camera returns to `return_preset`. Set that to the zoom level your return preset is saved at.

Get pan and tilt tracking well before enabling zooming. Then:

1. Measure `zoom_range_seconds`, the time the motor takes to travel from fully wide to fully zoomed at `zoom_speed`.
2. Set `zoom_magnification` to your lens's optical zoom ratio, so pan and tilt stay accurate at every zoom level.
3. Set `zooming: absolute`. Frigate drives zoom separately from pan and tilt in this mode, which is the more forgiving of the two.

`zooming: relative` moves zoom at the same time as pan and tilt. It needs the camera to honor an ONVIF stop that targets a single axis; if yours ignores that, set `per_axis_stop: false` and Frigate will move the axes in sequence instead.

## When the camera cannot keep up

A PTZ that moves more slowly than the object it is following will eventually lose it off the edge of the frame. By default Frigate then stops where the object was last seen and waits for something to reappear in that view, which is the one place the object is known not to be.

`search_on_loss` keeps the camera moving in the direction the object was travelling, and optionally widens the shot, giving it a chance to catch up:

```yaml
autotracking:
  search_on_loss:
    enabled: true
    # only act on a heading this fresh, in seconds
    duration: 2.0
    # how far to continue, as a fraction from centre to frame edge
    distance: 1.0
    # widen the view while searching, if zooming is enabled
    zoom_out: true
```

It only triggers when the object was **touching the edge of the frame** and had a measurable velocity. An object that disappears from the middle of the shot was a detection failure rather than something outpacing the camera, and the camera is already pointing at the best guess of where it is.

It runs once per lost object. If that single move does not find it, the normal `timeout` and return to preset take over, so a bad guess cannot sweep the camera away from the scene.

### Sweeping as a last resort

If continuing in the object's direction is not enough, a sweep scans further afield:

```yaml
autotracking:
  search_on_loss:
    enabled: true
    sweep:
      enabled: true
      # how many moves to make
      steps: 8
      # how far each move goes, as a fraction from centre to frame edge
      step_distance: 1.0
      # seconds to hold still after each step
      pause: 1.5
```

The sweep moves in **discrete steps rather than one continuous pan**. Frigate suppresses object detection while the PTZ is moving, so a camera panning steadily would sweep straight past the object without ever running a detection on it. Each step is followed by a `pause` long enough for detection to catch up.

`steps` multiplied by `step_distance`, halved, gives the number of frame widths covered: the default of 8 steps at 1.0 covers four frame widths either side of where the object was lost. A `step_distance` of 1.0 moves the view by half a frame, so consecutive views overlap and nothing is skipped between them.

The sweep starts in the direction the object was last travelling, stops the moment the object is found, and suppresses the return to preset until it has finished so it is not yanked back mid-scan.

:::warning

A sweep deliberately points the camera well away from the scene, for `steps` multiplied by `pause` seconds at minimum. Anything happening in front of the camera during that time is missed. It is off by default for that reason, and is best reserved for cameras whose PTZ genuinely cannot keep up.

:::

Note this is a guess, not tracking: nothing is detected during the move. Raising motor speed is the better first answer if your camera has headroom, since keeping the object in frame beats searching for it afterwards.

## Best practices and considerations

Every PTZ camera is different, so autotracking may not perform ideally in every situation. This experimental feature was initially developed using an EmpireTech/Dahua SD1A404XB-GNR.

The object tracker in Frigate estimates the motion of the PTZ so that tracked objects are preserved when the camera moves. In most cases 5 fps is sufficient, but if you plan to track faster moving objects, you may want to increase this slightly. Higher frame rates (> 10fps) will only slow down Frigate and the motion estimator and may lead to dropped frames, especially if you are using experimental zooming.

A fast [detector](object_detectors.md) is recommended. CPU detectors will not perform well or won't work at all. You can watch Frigate's [debug viewer](/usage/live#the-single-camera-view) for your camera to see a thicker colored box around the object currently being autotracked.

![Autotracking Debug View](/img/autotracking-debug.gif)

A full-frame zone in `required_zones` is not recommended, especially if you've calibrated your camera and there are `movement_weights` defined in the configuration file. Frigate will continue to autotrack an object that has entered one of the `required_zones`, even if it moves outside of that zone.

Some users have found it helpful to adjust the zone `inertia` value. See the [configuration reference](advanced/reference.md).

## Zooming

Zooming is a very experimental feature and may use significantly more CPU when tracking objects than panning/tilting only.

Absolute zooming makes zoom movements separate from pan/tilt movements. Most PTZ cameras will support absolute zooming. Absolute zooming was developed to be very conservative to work best with a variety of cameras and scenes. Absolute zooming usually will not occur until an object has stopped moving or is moving very slowly.

Relative zooming attempts to make a zoom movement concurrently with any pan/tilt movements. It was tested to work with some Dahua and Amcrest PTZs. But the ONVIF specification indicates that there no assumption about how the generic zoom range is mapped to magnification, field of view or other physical zoom dimension when using relative zooming. So if relative zooming behavior is erratic or just doesn't work, try absolute zooming.

You can optionally adjust the `zoom_factor` for your camera in your configuration file. Lower values will leave more space from the scene around the tracked object while higher values will cause your camera to zoom in more on the object. However, keep in mind that Frigate needs a fair amount of pixels and scene details outside of the bounding box of the tracked object to estimate the motion of your camera. If the object is taking up too much of the frame, Frigate will not be able to track the motion of the camera and your object will be lost.

The range of this option is from 0.1 to 0.75. The default value of 0.3 is conservative and should be sufficient for most users. Because every PTZ and scene is different, you should experiment to determine what works best for you.

## Usage applications

In security and surveillance, it's common to use "spotter" cameras in combination with your PTZ. When your fixed spotter camera detects an object, you could use an automation platform like Home Assistant to move the PTZ to a specific preset so that Frigate can begin automatically tracking the object. For example: a residence may have fixed cameras on the east and west side of the property, capturing views up and down a street. When the spotter camera on the west side detects a person, a Home Assistant automation could move the PTZ to a camera preset aimed toward the west. When the object enters the specified zone, Frigate's autotracker could then continue to track the person as it moves out of view of any of the fixed cameras.

## Troubleshooting and FAQ

### Camera Compatibility

<FaqItem id="which-ptz-camera-should-i-use-for-autotracking" question="Which PTZ camera should I use for autotracking?">

See the community-maintained list of [ONVIF PTZ camera recommendations](cameras.md#onvif-ptz-camera-recommendations) for cameras and brands reported to work (and not work) with autotracking. This is not an exhaustive list that is frequently updated, so other cameras not listed may also work well. Frigate's autotracking was developed with a Dahua SD1A404XB-GNR (now sold as the EmpireTech PTZ1A4M-4X-S2), and Dahua / EmpireTech PTZs are the most consistently reported as working well.

When comparing models:

- Verify ONVIF support first. See [Checking ONVIF camera support](#checking-onvif-camera-support) above.
- Favor a camera with a fast PTZ motor. Cameras with slow motors may fail [calibration](#calibration) and will struggle to keep up with objects that move across the field of view quickly.

</FaqItem>

<FaqItem id="does-autotracking-work-with-reolink-ptz-cameras" question="Does autotracking work with Reolink PTZ cameras?">

Not out of the box, but it can work with extra setup. Reolink cameras (including the TrackMix series) lack the ONVIF FOV RelativeMove firmware support that Frigate's autotracker normally uses. They do support ONVIF `ContinuousMove`, so you can set `movement_mode: continuous` and measure the movement timing values described in [Cameras without FOV RelativeMove](#cameras-without-fov-relativemove).

Be aware this is dead reckoning: nothing on the camera reports where it actually ended up, so tracking is less precise than on a camera with native support, and it needs per-camera tuning. Check that your model reports the ONVIF `MoveStatus` parameter, which the included tuning script will tell you. If you would rather not tune anything, the tracking feature built into the camera's firmware is proprietary and operates independently of Frigate.

</FaqItem>

<FaqItem id="im-seeing-an-error-in-the-logs-that-my-camera-is-still-in-onvif-moving-status-what-does-this-mean" question={"I'm seeing an error in the logs that my camera \"is still in ONVIF 'MOVING' status.\" What does this mean?"}>

There are two possible known reasons for this (and perhaps others yet unknown): a slow PTZ motor or buggy camera firmware. Frigate uses an ONVIF parameter provided by the camera, `MoveStatus`, to determine when the PTZ's motor is moving or idle. According to some users, Hikvision PTZs (even with the latest firmware), are not updating this value after PTZ movement. Unfortunately there is no workaround to this bug in Hikvision firmware, so autotracking will not function correctly and should be disabled in your config. This may also be the case with other non-Hikvision cameras utilizing Hikvision firmware, such as some Annke models. In rare cases the vendor may provide fixed firmware on request; for example, Annke has supplied firmware that resolves this for the CZ504 (see the [camera recommendations list](cameras.md#onvif-ptz-camera-recommendations)).

</FaqItem>

<FaqItem id="calibration-seems-to-have-completed-but-the-camera-is-not-actually-moving-to-track-my-object-why" question="Calibration seems to have completed, but the camera is not actually moving to track my object. Why?">

Some cameras have firmware that reports that FOV RelativeMove, the ONVIF command that Frigate uses for autotracking, is supported. However, if the camera does not pan or tilt when an object comes into the required zone, your camera's firmware does not actually support FOV RelativeMove. One such camera is the Uniview IPC672LR-AX4DUPK. It actually moves its zoom motor instead of panning and tilting and does not follow the ONVIF standard whatsoever.

</FaqItem>

### Calibration Issues

<FaqItem id="i-tried-calibrating-my-camera-but-the-logs-show-that-it-is-stuck-at-0-and-frigate-is-not-starting-up" question="I tried calibrating my camera, but the logs show that it is stuck at 0% and Frigate is not starting up.">

This is often caused by the same reason as the "MOVING" status error above - the `MoveStatus` ONVIF parameter is not changing due to a bug in your camera's firmware. Also, see the note above: Frigate's web UI and all other cameras will be unresponsive while calibration is in progress. This is expected and normal. But if you don't see log entries every few seconds for calibration progress, your camera is not compatible with autotracking.

</FaqItem>

<FaqItem id="frigate-reports-an-error-saying-that-calibration-has-failed-why" question="Frigate reports an error saying that calibration has failed. Why?">

Calibration measures the amount of time it takes for Frigate to make a series of movements with your PTZ. This error message is recorded in the log if these values are too high for Frigate to support calibrated autotracking. This is often the case when your camera's motor or network connection is too slow or your camera's firmware doesn't report the motor status in a timely manner.

Some things to try:

- If your camera's firmware has a PTZ or motor speed setting, set it to the fastest available speed and calibrate again.
- Run without calibration: remove the `movement_weights` line from your config, set `calibrate_on_startup` to `False`, and restart.

If calibration consistently fails, this often means your camera's motor is too slow and autotracking will behave unpredictably or won't be able to keep up with moving objects.

</FaqItem>

<FaqItem id="autotracking-is-erratic-or-moves-the-camera-in-the-wrong-direction" question="Autotracking is erratic, moves the camera in the wrong direction, or zooms past my object. Why?">

Frigate uses the `movement_weights` measured during calibration to predict how far the camera needs to move to keep an object centered, so inaccurate values produce movements that don't seem to make sense: overshooting, moving the opposite direction, or zooming in on an object's last known position and losing it entirely. This is almost always a calibration issue.

- Remove the `movement_weights` entry from your config and restart Frigate to run without calibration. If tracking improves, try recalibrating.
- Recalibrate several times. The `movement_weights` values should be close to each other after each run. If they vary significantly between runs, your camera may not be reporting its motor status reliably, and you may get better results without calibration.
- If you are using zooming, a high `zoom_factor` can cause the camera to zoom in too far and lose the object. Try a lower value.

Remember to recalibrate whenever you change your `return_preset`, change your camera's detect `fps`, or enable zooming after calibrating with it disabled.

</FaqItem>

### Tracking Behavior

<FaqItem id="the-autotracker-loses-track-of-my-object-why" question="The autotracker loses track of my object. Why?">

There are many reasons this could be the case. If you are using experimental zooming, your `zoom_factor` value might be too high, the object might be traveling too quickly, the scene might be too dark, there are not enough details in the scene (for example, a PTZ looking down on a driveway or other monotone background without a sufficient number of hard edges or corners), or the scene is otherwise less than optimal for Frigate to maintain tracking.

Your camera's shutter speed may also be set too low so that blurring occurs with motion. Check your camera's firmware to see if you can increase the shutter speed.

Watching Frigate's debug view can help to determine a possible cause. The autotracked object will have a thicker colored box around it. If the camera consistently zooms in on the object and then loses it, see [Autotracking is erratic, moves the camera in the wrong direction, or zooms past my object. Why?](#autotracking-is-erratic-or-moves-the-camera-in-the-wrong-direction) above.

</FaqItem>

<FaqItem id="im-seeing-this-error-in-the-logs-autotracker-motion-estimator-couldnt-get-transformations-what-does-this-mean" question={"I'm seeing this error in the logs: \"Autotracker: motion estimator couldn't get transformations\". What does this mean?"}>

To maintain object tracking during PTZ moves, Frigate tracks the motion of your camera based on the details of the frame. If you are seeing this message, it could mean that your `zoom_factor` may be set too high, the scene around your detected object does not have enough details (like hard edges or color variations), or your camera's shutter speed is too slow and motion blur is occurring. Try reducing `zoom_factor`, finding a way to alter the scene around your object, or changing your camera's shutter speed.

</FaqItem>

<FaqItem id="why-does-object-detection-pause-briefly-when-the-camera-moves" question="Why does object detection pause briefly when the camera moves?">

When the PTZ moves, the entire frame changes at once. Frigate's motion detection treats sudden scene-wide changes (like a lightning flash, an infrared mode switch, or a camera move) specially and pauses detection momentarily until the scene stabilizes. This is expected and normal, and detection resumes shortly after the camera stops moving. If detection does not resume once the camera is stationary, use the [debug view](/usage/live#the-single-camera-view) to see what is happening.

</FaqItem>

<FaqItem id="can-i-turn-autotracking-on-and-off-automatically" question="Can I turn autotracking on and off automatically?">

Yes. Autotracking can be toggled per camera at runtime over MQTT with the [`frigate/<camera_name>/ptz_autotracker/set`](../integrations/mqtt.md#frigatecamera_nameptz_autotrackerset) topic, and the [Home Assistant integration](../integrations/home-assistant.md) exposes a switch for it. This pairs well with the "spotter" camera automations described in [Usage applications](#usage-applications) above, for example only enabling autotracking at night or when nobody is home.

</FaqItem>
