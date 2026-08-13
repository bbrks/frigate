from enum import Enum

from pydantic import Field, field_validator

from ..base import FrigateBaseModel
from ..env import EnvString
from .objects import DEFAULT_TRACKED_OBJECTS

__all__ = [
    "MovementModeEnum",
    "OnvifConfig",
    "PtzAutotrackConfig",
    "PtzContinuousMoveConfig",
    "ZoomingModeEnum",
]


class ZoomingModeEnum(str, Enum):
    disabled = "disabled"
    absolute = "absolute"
    relative = "relative"


class MovementModeEnum(str, Enum):
    auto = "auto"
    relative = "relative"
    continuous = "continuous"


class PtzContinuousMoveConfig(FrigateBaseModel):
    """Tuning for cameras driven by timed ContinuousMove instead of RelativeMove.

    Cameras in this mode have no positional move primitive and no position
    feedback, so a move of a given size is performed by running the motor at a
    known velocity for a computed duration (dead reckoning). The *_fov_seconds
    values are the measurement that converts a requested field-of-view fraction
    into that duration, and must be measured per camera.
    """

    pan_speed: float = Field(
        default=0.5,
        title="Pan speed",
        description="ONVIF pan velocity used for continuous moves, as a fraction of the camera's maximum speed.",
        gt=0.0,
        le=1.0,
    )
    tilt_speed: float = Field(
        default=0.5,
        title="Tilt speed",
        description="ONVIF tilt velocity used for continuous moves, as a fraction of the camera's maximum speed.",
        gt=0.0,
        le=1.0,
    )
    zoom_speed: float = Field(
        default=0.5,
        title="Zoom speed",
        description="ONVIF zoom velocity used for continuous moves, as a fraction of the camera's maximum speed.",
        gt=0.0,
        le=1.0,
    )
    pan_fov_seconds: float = Field(
        default=1.0,
        title="Seconds to pan one frame width",
        description="Seconds of movement at pan_speed needed to pan across one full frame width. Measure this with the PTZ tuning script.",
        gt=0.0,
        le=60.0,
    )
    tilt_fov_seconds: float = Field(
        default=1.0,
        title="Seconds to tilt one frame height",
        description="Seconds of movement at tilt_speed needed to tilt across one full frame height. Measure this with the PTZ tuning script.",
        gt=0.0,
        le=60.0,
    )
    zoom_range_seconds: float = Field(
        default=3.0,
        title="Seconds to cross the zoom range",
        description="Seconds of movement at zoom_speed needed to travel the full optical zoom range.",
        gt=0.0,
        le=60.0,
    )
    zoom_magnification: float = Field(
        default=1.0,
        title="Optical zoom ratio",
        description="The camera's optical zoom ratio, for example 3.0 for a 3x lens. Zooming in narrows the field of view, so the same movement covers more of the frame; this lets pan and tilt stay accurate while zoomed. Leave at 1.0 to disable the correction.",
        ge=1.0,
        le=50.0,
    )
    gain: float = Field(
        default=0.8,
        title="Movement gain",
        description="Scales every computed move duration. Values below 1 deliberately undershoot so tracking converges instead of oscillating around the target.",
        gt=0.0,
        le=2.0,
    )
    dead_zone: float = Field(
        default=0.0,
        title="Dead zone",
        description="How far from the centre an object may sit, as a fraction of the frame, before the camera moves at all. 0.15 lets it wander anywhere in the middle 30% of the frame. Raise this if the camera hunts back and forth around a stationary object.",
        ge=0.0,
        le=0.45,
    )
    ramp_seconds: float = Field(
        default=0.0,
        title="Motor ramp time",
        description="Time the motor spends getting up to speed, added to every move. A motor accelerating from rest covers less ground per second at the start, so without this correction short moves fall short and long ones overshoot.",
        ge=0.0,
        le=5.0,
    )
    min_move_seconds: float = Field(
        default=0.1,
        title="Minimum move duration",
        description="Moves shorter than this are skipped, because ONVIF round trip time rather than motor travel would dominate them.",
        ge=0.0,
        le=5.0,
    )
    max_move_seconds: float = Field(
        default=2.0,
        title="Maximum move duration",
        description="Upper bound on any single continuous move, limiting how far the camera can travel from one bad detection.",
        gt=0.0,
        le=10.0,
    )
    min_velocity: float = Field(
        default=0.1,
        title="Minimum velocity",
        description="Velocities scaled below this value are dropped to zero, since most motors ignore very low speeds instead of moving slowly.",
        ge=0.0,
        le=1.0,
    )
    invert_pan: bool = Field(
        default=False,
        title="Invert pan",
        description="Reverse the pan direction if the camera moves the wrong way during tracking.",
    )
    invert_tilt: bool = Field(
        default=False,
        title="Invert tilt",
        description="Reverse the tilt direction if the camera moves the wrong way during tracking.",
    )
    per_axis_stop: bool = Field(
        default=True,
        title="Stop axes independently",
        description="Stop pan/tilt and zoom separately so they can move concurrently. Disable if the camera ignores a Stop that targets only one axis.",
    )
    preset_zoom_level: float = Field(
        default=0.0,
        title="Preset zoom level",
        description="Zoom level assumed to be active after returning to the autotracking return preset. Used to resync the estimated zoom level, which has no feedback to correct drift.",
        ge=0.0,
        le=1.0,
    )


class PtzAutotrackConfig(FrigateBaseModel):
    enabled: bool = Field(
        default=False,
        title="Enable Autotracking",
        description="Enable or disable automatic PTZ camera tracking of detected objects.",
    )
    calibrate_on_startup: bool = Field(
        default=False,
        title="Calibrate on start",
        description="Measure PTZ motor speeds on startup to improve tracking accuracy. Frigate will update config with movement_weights after calibration.",
    )
    zooming: ZoomingModeEnum = Field(
        default=ZoomingModeEnum.disabled,
        title="Zoom mode",
        description="Control zoom behavior: disabled (pan/tilt only), absolute (most compatible), or relative (concurrent pan/tilt/zoom).",
    )
    zoom_factor: float = Field(
        default=0.3,
        title="Zoom factor",
        description="Control zoom level on tracked objects. Lower values keep more scene in view; higher values zoom in closer but may lose tracking. Values between 0.1 and 0.75.",
        ge=0.1,
        le=0.75,
    )
    track: list[str] = Field(
        default=DEFAULT_TRACKED_OBJECTS,
        title="Tracked objects",
        description="List of object types that should trigger autotracking.",
    )
    required_zones: list[str] = Field(
        default_factory=list,
        title="Required zones",
        description="Objects must enter one of these zones before autotracking begins.",
    )
    return_preset: str = Field(
        default="home",
        title="Return preset",
        description="ONVIF preset name configured in camera firmware to return to after tracking ends.",
    )
    timeout: int = Field(
        default=10,
        title="Return timeout",
        description="Wait this many seconds after losing tracking before returning camera to preset position.",
    )
    movement_weights: str | list[str] | None = Field(
        default_factory=list,
        title="Movement weights",
        description="Calibration values automatically generated by camera calibration. Do not modify manually.",
    )
    enabled_in_config: bool | None = Field(
        default=None,
        title="Original autotrack state",
        description="Internal field to track whether autotracking was enabled in configuration.",
    )

    @field_validator("movement_weights", mode="before")
    @classmethod
    def validate_weights(cls, v):
        if v is None:
            return None

        if isinstance(v, str):
            weights = list(map(str, map(float, v.split(","))))
        elif isinstance(v, list):
            weights = [str(float(val)) for val in v]
        else:
            raise ValueError("Invalid type for movement_weights")

        if len(weights) != 6:
            raise ValueError(
                "movement_weights must have exactly 6 floats, remove this line from your config and run autotracking calibration"
            )

        return weights


class OnvifConfig(FrigateBaseModel):
    host: EnvString = Field(
        default="",
        title="ONVIF host",
        description="Host (and optional scheme) for the ONVIF service for this camera.",
    )
    port: int = Field(
        default=8000,
        title="ONVIF port",
        description="Port number for the ONVIF service.",
    )
    user: EnvString | None = Field(
        default=None,
        title="ONVIF username",
        description="Username for ONVIF authentication; some devices require admin user for ONVIF.",
    )
    password: EnvString | None = Field(
        default=None,
        title="ONVIF password",
        description="Password for ONVIF authentication.",
    )
    tls_insecure: bool = Field(
        default=False,
        title="Disable TLS verify",
        description="Skip TLS verification and disable digest auth for ONVIF (unsafe; use in safe networks only).",
    )
    profile: str | None = Field(
        default=None,
        title="ONVIF profile",
        description="Specific ONVIF media profile to use for PTZ control, matched by token or name. If not set, the first profile with valid PTZ configuration is selected automatically.",
    )
    movement_mode: MovementModeEnum = Field(
        default=MovementModeEnum.auto,
        title="Movement mode",
        description="How PTZ moves are performed: auto (use the camera's FOV RelativeMove when available, otherwise fall back to timed continuous moves), relative (require FOV RelativeMove), or continuous (always use timed continuous moves).",
    )
    continuous_move: PtzContinuousMoveConfig = Field(
        default_factory=PtzContinuousMoveConfig,
        title="Continuous move tuning",
        description="Tuning for cameras that lack FOV RelativeMove and must be driven by timed continuous moves.",
    )
    autotracking: PtzAutotrackConfig = Field(
        default_factory=PtzAutotrackConfig,
        title="Autotracking",
        description="Automatically track moving objects and keep them centered in the frame using PTZ camera movements.",
    )
    ignore_time_mismatch: bool = Field(
        default=False,
        title="Ignore time mismatch",
        description="Ignore time synchronization differences between camera and Frigate server for ONVIF communication.",
    )
