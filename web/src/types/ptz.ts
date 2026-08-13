type PtzFeature =
  | "pt"
  | "zoom"
  | "pt-r"
  | "zoom-r"
  | "zoom-a"
  | "pt-r-fov"
  | "focus"
  // Cameras without a positional move command have these emulated with timed
  // continuous moves. The base feature is advertised alongside each of these,
  // so consumers only need the marker to tell the user how it is achieved.
  | "pt-r-fov-emulated"
  | "zoom-a-emulated"
  | "zoom-r-emulated";

export type OnvifProfile = {
  name: string;
  token: string;
};

export type CameraPtzInfo = {
  name: string;
  features: PtzFeature[];
  presets: string[];
  profiles: OnvifProfile[];
};
