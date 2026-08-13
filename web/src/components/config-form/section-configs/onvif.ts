import type { SectionConfigOverrides } from "./types";

const onvif: SectionConfigOverrides = {
  base: {
    sectionDocs: "/configuration/cameras#setting-up-camera-ptz-controls",
    fieldDocs: {
      autotracking: "/configuration/autotracking",
      "autotracking.calibrate_on_startup":
        "/configuration/autotracking#calibration",
      "autotracking.search_on_loss":
        "/configuration/autotracking#when-the-camera-cannot-keep-up",
      movement_mode:
        "/configuration/autotracking#cameras-without-fov-relativemove",
      continuous_move:
        "/configuration/autotracking#measuring-your-cameras-movement",
    },
    fieldOrder: [
      "host",
      "port",
      "user",
      "password",
      "profile",
      "tls_insecure",
      "ignore_time_mismatch",
      "movement_mode",
      "continuous_move",
      "autotracking",
    ],
    hiddenFields: [
      "autotracking.enabled_in_config",
      "autotracking.movement_weights",
    ],
    // continuous_move is a block of measured tuning values that only matter for
    // cameras without FOV RelativeMove, so keep it out of the default view
    advancedFields: [
      "tls_insecure",
      "ignore_time_mismatch",
      "movement_mode",
      "continuous_move",
    ],
    overrideFields: [],
    restartRequired: ["autotracking.calibrate_on_startup"],
    fieldMessages: [
      {
        key: "autotracking-no-zones",
        field: "autotracking.required_zones",
        messageKey: "configMessages.onvif.autotrackingNoZones",
        severity: "error",
        position: "before",
        condition: (ctx) => {
          if (ctx.level !== "camera") return false;
          const zones = ctx.fullCameraConfig?.zones;
          return (
            !zones ||
            typeof zones !== "object" ||
            Object.keys(zones).length === 0
          );
        },
      },
    ],
    uiSchema: {
      host: {
        "ui:options": { size: "sm" },
      },
      password: {
        "ui:widget": "password",
      },
      profile: {
        "ui:widget": "onvifProfile",
      },
      autotracking: {
        required_zones: {
          "ui:widget": "zoneNames",
        },
        return_preset: {
          "ui:options": { size: "sm" },
          "ui:widget": "ptzPresets",
        },
        track: {
          "ui:widget": "objectLabels",
        },
        zooming: {
          "ui:options": {
            size: "xs",
            enumI18nPrefix: "onvif.autotracking.zooming",
          },
        },
      },
      movement_mode: {
        "ui:options": {
          size: "xs",
          enumI18nPrefix: "onvif.movement_mode",
        },
      },
    },
  },
};

export default onvif;
