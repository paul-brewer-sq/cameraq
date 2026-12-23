# IMX477 exposure verification • December 23, 2026

## Field diagnosis

The December 22 mission at 15:06:47 EST used Adaptive V2, 8 mm, 11 s ceiling,
20 s interval, 14 h 5 min duration and 2,535 planned slots. The mission settings
and all 86 recorded frames agree. Zero in the start log is the native metering
seed. The last JPEG, saved at 15:35:08, used 303 µs. The controller commanded
333.522 µs next, submitted as 334. Four attempts at frame 87 rejected 303 µs
until the verification deadline. Three camera reinitializations did not change
the result. The application exhausted its recovery budget at 15:35:48.
The watchdog never fired. The partial 1080p preview completed at 15:35:54.

The December 20 checkout was 7001f0b. It used a 25 µs or 2% allowance,
whichever was larger. Commit 26380ac raised the short downward allowance to
28 µs on full-size IMX477 output. That covered the first four known cases.
The later diagnostic changes instrumented the same comparison. The December
22 build f51faa7 still rejected readings below 306 µs for a 334 µs command.
No scheduling, preview-encoding or connectivity change is needed to reproduce
the fault. Replaying the new gate on the 2,190 December 20 shutter pairs
accepts every one. Their shortest actual shutter was 4,532 µs.

## Response measurements

The tested Pi used libcamera 0.7.1+rpt20260609-1, Picamera2 0.3.36 and
4056 × 3040 BGGR_PISP_COMP1 sensor mode. V4L2 reported 19,157 horizontal
blanking pixels, 840 MHz pixel rate, at least 48 vertical blanking lines
and four minimum integration lines. This gives 23,213 / 840 = 27.634524 µs
per line at minimum horizontal blanking. Minimum shutter metadata is 110 µs
and the minimum frame duration is 85,335 µs. Both accompany the mode check.

The test compared the exposure-line control with frame metadata on cold start,
after preview, with continuous ascending and descending commands, repeated
stream starts, fixed 100 ms frame limits and long exposures. It retained
640 verified observations across 243 commands from 110 µs to 15 s. All 235
repeated commands gave consistent settled shutters. Two end-of-stream samples
lacked the extra frames needed for independent attribution and were excluded.
Both settings were separately retested. The previous gate would reject 34 of
these distinct commands. The [measured pairs](../tests/imx477_response.csv)
are regression inputs. This study does not characterize operation beyond 15 s.

| Request (µs) | Reported (µs) | Shortfall (µs) |
|---:|---:|---:|
| 110 | 110 | 0 |
| 193 | 138 | 55 |
| 334 | 303 | 31 |
| 359 | 303 | 56 |
| 360 | 359 | 1 |
| 525 | 497 | 28 |
| 607 | 580 | 27 |
| 1,022 | 994 | 28 |
| 1,050 | 1,022 | 28 |
| 100,000 | 99,373 | 627 |
| 1,000,000 | 999,374 | 626 |
| 11,000,000 | 10,999,258 | 742 |
| 15,000,000 | 14,998,969 | 1,031 |

## Why two steps can disappear

The Pi [camera helper](https://github.com/raspberrypi/libcamera/blob/main/src/ipa/rpi/cam_helper/cam_helper.cpp)
truncates to whole lines, accounts for blanking, then converts the count back
to a [floating-point duration in nanoseconds](https://github.com/raspberrypi/libcamera/blob/main/include/libcamera/base/utils.h).
The [IPA control path](https://github.com/raspberrypi/libcamera/blob/main/src/ipa/rpi/common/ipa_base.cpp)
converts that duration to an integer line count again. The second quotient
can fall just below an integer. At 334 µs, the nominal 12-line duration is
331.614 µs. The installed IPA debug trace reports 331.61 µs and 11 lines.
V4L2 confirms 11. The result, 303.980 µs, truncates to 303 in metadata.
The 12-line bin disappears on this system. The next transition is 360 → 359.
The same mechanism affects other bins. A 31 µs allowance would still reject
359 → 303 and 193 → 138. Gain can change the brightness independently.

## Application policy

- Keep the original command. Resubmitting a rounded reading can shorten it again.
  Match either the nominal or twice-truncated whole-line response through
  84,727 µs in the profiled mode. The measured mapping alone is insufficient to
  infer that a queued frame is current. On an already running stream, discard
  nine requests after a changed fixed shutter through the measured 100 ms
  live range. For example, changing 84,727 to 84,728 µs returned nine queued
  84,699 µs readings before 84,727 µs. Both fit the new integration margin.
  Fresh starts have no preview backlog. Longer streaming changes have no
  measured fixed queue depth. Reject repeated or older sensor timestamps
  when present. Use the same request for the JPEG and metadata.
- With longer fixed frame limits through 15 s, bound downward error using the
  [22-line integration margin and long-exposure shifts](https://github.com/raspberrypi/libcamera/blob/main/src/ipa/rpi/cam_helper/cam_helper_imx477.cpp),
  two conversion lines and one shifted quantum, capped at 2%. Other modes and
  unmeasured durations retain the existing 2% / 25 µs fallback. Reject invalid
  exposure metadata and every reading above the Adaptive ceiling.
- Valid rounded frames retain the submitted value, measured shutter and gains,
  frame duration, verification class, sensor timestamp, settling time and
  discarded count. Adaptive V2 calculates a bounded increment from actual
  exposure and gain, carrying the fractional command across quantization bins.
  It holds that command inside the deadband.
- Valid but mismatched controls consume the slot and record a structured
  exposure failure. Continue on the original grid with the same deadline.
  At default settings four consecutive failures terminate the mission. This
  does not cycle responsive hardware. Missing or invalid metadata and genuine
  worker faults still have bounded camera recovery. A timeout consumes its
  slot. Image storage errors stop capture without camera retries. Previously
  saved frames and the partial-preview path remain intact.
