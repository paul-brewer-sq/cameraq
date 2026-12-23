# CameraQ Exposure Control V2

Adaptive is experimental. The transition through a real sunset, twilight and starlight still needs field validation.

## Configure, set, verify and capture

| Mode | Shutter | Use |
| --- | --- | --- |
| Auto | Native metering and gain, no CameraQ controller | Daylight |
| Manual | Fixed operator request | Night, or any scene needing a fixed shutter |
| Adaptive | Native starting measurement, then feedback up to the selected nighttime target | Changing light |

1. On Control choose a mode. Select the installed lens for Manual or Adaptive. Enter seconds or choose **Use recommendation** to copy the approximate star-trail guideline, `500 / (5.6 × focal length in mm)`. Changing the lens preserves your input. The guideline is independent of the sensor and cadence checks.
2. Choose the start-to-start interval, duration and Now, Delay or Time of Day. Times use the Pi clock. For example, try Adaptive, 6 mm, 15 s target, 45 s interval, 10 hours and a future 1 PM start. That offers 800 nominal slots and about 26.7 seconds of review video at 30 fps.
3. Press **Set Capture Configuration**. Verify **Configuration set** and the saved values under **Camera Configuration**. This writes the next plan to disk. The clock starts or the schedule is armed only when you press **Begin Timelapse**. Edits block that button until applied or discarded. Time of Day runs once at the next matching minute.
4. After launch, compare the current mission with the next saved plan. Actual exposure and gain come from completed frames. Check for dropped slots, highlight protection and target attainment. A target is a ceiling. Bright conditions can keep the shutter shorter.

**Capture Still** continues to take one image with the displayed Manual shutter, including a draft, or native metering otherwise. The CLI command `cameraq exposure` inspects the running job. `cameraq exposure auto` or `cameraq exposure 5` explicitly takes over beginning with the next frame and ends adaptive control for that job. The in-flight frame and saved defaults are unchanged. Mission metadata retains the initial plan, current capture settings and override history.

## Persistence and migration

Opening Control leaves the original file untouched. A positive legacy shutter is shown as Manual for review. The old zero value meant Adaptive V1 in the time-lapse UI and native Auto for stills and numeric API requests. A legacy plan has no explicit mode. Review it, choose the intended mode and set the configuration before starting from Control. Old scheduled missions retain their own settings, including the V1 adaptive flag.

The UI uses `PUT /api/config/timelapse` with `exposure_mode`, `lens_mm`, `interval_seconds`, duration, `start_mode` with delay components or Pi-local clock time as applicable and `allow_skipped_slots`. Only Manual uses a positive `exposure_time_seconds`. Only Adaptive sets `nighttime_target_seconds`. Validation runs before the normal fsync and atomic file replacement. Each device can reload the saved settings after disconnects or restarts.

Control sends the returned timelapse object as `committed` to `POST /api/timelapse/start`. A stale snapshot returns 409. With V2 defaults, an empty request or mission name alone starts those defaults. Explicit legacy per-run settings retain numeric semantics, including the V1 opt-in `adaptive_exposure: true`. A legacy numeric-only settings write requires a fresh mode review. Scheduled and running missions use separate snapshots. Image and orientation changes are locked during those jobs. On restart a running Adaptive V2 job can reuse its last reserved shutter request within bounds. The metering filters start fresh.

## Feedback and limits

The first saved Adaptive frame uses native metering. If it exceeds the ceiling, the worker requests the ceiling and waits for a compliant frame. Picamera2 reports the exposure and gains of the saved request. The [exposure verifier](exposure-response.md) checks the IMX477 timing profile and discards stale frames. Adaptive rejects frames above the operator ceiling. Responsive control failures consume a slot and have a bounded consecutive failure budget. The worker retains the existing AE and manual shutter controls. Gain is managed by the camera stack with no separate gain or white-balance control. Check for shifts when leaving AE.

The controller samples the JPEG at 80 × 60, takes median normalized luma and estimates the fraction with any RGB channel at least 250. Both measurements use 30% new data and 70% history. The desired luma falls from 0.32 to 0.11 over eight stops of shutter time from 20 ms to 5.12 s. Above 2.5% filtered clipping, the controller applies downward pressure even when the median is dark. Suggested changes use log base 2 of the brightness ratio, a 0.25 EV deadband, 0.18 proportional response and a ±0.10 EV step limit. It can shorten as the sun enters and lengthen as it sets. At 45 s cadence, ten stops take at least 75 minutes. Test the ramp before relying on it for fast twilight. JPEG statistics approximate rendered brightness and can miss tiny highlights.

V2 computes the increment from the measured shutter multiplied by the ratio of current to preceding total gain (analogue × digital). The fractional command carries sub-line adjustments across frames. The increment is bounded by the existing EV step and a zero step holds the command. Missing gains default to unity. This leaves the V1 cadence budget intact.

The Pi reported a sensor range of 0.000110–694.422939 s in the tested IMX477 configuration. Read the active range again when changing hardware. When unavailable the UI labels it unavailable. A mock or missing reading is never reported as an actual measured shutter. The internal fallback seed is 0.01 s. The upper bound in V2 is the operator's validated target. Adaptive requires at least a one-second interval.

## Cadence evidence

The December 2 mission used 11 s at 15 s intervals. Its 960 JPEGs have a median separation of 29.99983 s over an eight-hour window with 960 missed slots. It had no per-frame exposure telemetry. On December 16, single full-resolution stills on the pre-V2 Pi with preview off took 1.732 s in native Auto, 23.038 s at 11 s and 30.325 s at 15 s. These are appliance-reported elapsed times, one sample each, including camera and file operations.

The previous fixed path first waited for matching metadata and then requested another image. Those times are consistent with two shutter periods plus overhead. V2 time-lapse saves the first matching request and reads its own metadata. The original still path remains. Without preview, each capture starts the camera, waits 0.75 s for warm-up and stops it afterward. Preview keeps the camera running but also processes a stream and may leave queued frames. Continuous operation needs a separate benchmark before relying on it. Worker isolation, recovery and capture timeouts still apply.

V1 reserved 0.9 s for startup, readout and JPEG I/O and allowed four sensor periods to absorb queued frames. Its ceiling was the smaller of the sensor maximum and `(interval − 0.9) / 4`. At 15 s this allowed only 3.525 s. This remains available for legacy V1 captures.

V2 rejects intervals shorter than the shutter or target. Below the provisional planning guard of two shutter periods plus 2 s, acknowledge possible skipped slots explicitly or increase the interval. Try **30 s for 11 s** and **45 s for 15 s** with preview off. These are conservative trial settings based on the old pipeline. Measure repeated V2 frames, especially when the shutter changes. Late slots are skipped, the stop time stays fixed and an in-progress frame may finish afterward.

## Field analysis

Read each mission's `logs/adaptive-exposure.jsonl` for Adaptive and `logs/exposure.jsonl` for Manual or Auto. A live takeover may span both. Join by frame number and plot actual seconds against timestamp (save completion). A zero request denotes native metering. Missing measured values are null. Rows include gain, scene statistics, mode, controller state, discarded settling frames, slot index, cumulative skips and elapsed capture time including recovery and image commit, excluding subsequent JPEG metering. Adaptive also records the next request, change in EV, limit and whether the measured shutter reached 98% of target. Compare with original imagery and mission metadata. Metering or log I/O failures are warnings.

## Deployment and rollback

With capture, schedules and encoding idle, record the Pi revision and save a private copy of `config/cameraq.json` outside the repository. The pre-V2 Media Library checkpoint is `a60bc4fb3687fc2da7e70a4a94a153896cabef0c`. Fast-forward only on `feature/bootstrap-v0.1`, restart the cameraq service and verify Control, camera health, Library and the original settings. Test all modes and confirm measured shutter and cadence on hardware.

To roll back while idle, save the V2 settings separately, then run in the Pi checkout:

```sh
git switch --detach a60bc4fb3687fc2da7e70a4a94a153896cabef0c
# If V2 settings were saved, restore the private pre-deployment configuration here.
sudo systemctl restart cameraq
```

Verify the camera is ready and Library media are present. The old UI again uses V1 Auto semantics. Switch back to the development branch and restart to return to V2. No hard reset, history rewrite or media removal is required.
