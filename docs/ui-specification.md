# cameraQ UI Specification

## 1. UI objective

The cameraQ interface should look and behave like the control surface of a dedicated imaging appliance.

It should be:

- Dark, restrained, and technical
- Readable in indoor and field environments
- Responsive on laptop, tablet, and phone
- Clear about system state
- Efficient rather than decorative
- Free of frontend-framework dependencies

## 2. Frontend technology

- HTML
- CSS
- Vanilla JavaScript
- Fetch API
- No React
- No Vue
- No TypeScript requirement
- No npm build process
- No client-side routing framework

## 3. Primary layout

The initial interface should include:

- Top application header
- Main preview area
- Primary preview and capture controls
- Operational tabs or panes
- Status indicators
- Log pane

The working tabs shall be:

- Camera
- Image
- Orientation
- Capture Settings
- Storage Status
- System Status
- Log
- Media Library (separate browser page)

The exact responsive arrangement may change by screen width, but the names and functions should remain stable.

## 4. Header

The header shall display:

- cameraQ branding
- Application version
- Camera state
- Mission state
- Power or system warning indicator
- Connection status

The product name shall be displayed as:

**cameraQ**

## 5. Preview area

The preview area shall:

- Show a neutral placeholder when preview is stopped
- Show the browser-delivered camera preview when active
- Show a clear error state when preview fails
- Preserve aspect ratio
- Avoid stretching
- Provide a visible loading state
- Work without a desktop preview window
- Provide a Rule of Thirds overlay toggle that is off by default
- Apply composition overlays only in the browser preview layer, never in MJPEG source frames or
  saved still/time-lapse images
- Resize overlays to the displayed image bounds for landscape, portrait, and future preview sizes

The preview overlay layer shall use declarative overlay names so future crosshair, horizon, golden
ratio, or similar aids can be added without changing camera or capture code. Overlay rendering must
be pointer-free and low-overhead.

Primary controls near the preview:

- Preview stateful button
- Capture Still
- Time-lapse stateful button

The Preview button shall read `Start Preview` in muted red when inactive, then read
`Stop Preview` and appear green when active. Time-lapse controls are state-driven:

- Idle: `Begin Time Lapse`.
- Scheduled: amber `Time Lapse Scheduled` status plus `Cancel Scheduled Mission`.
- Running: blue `Time Lapse in Progress` status plus `Stop Time Lapse`.
- Stopping: disabled `Stopping Timelapse…` action and copy explaining that an in-flight
  capture is finishing safely.
- Generating preview: `Generating Preview` in mission/status surfaces while capture
  controls remain available for another mission; a user stop identifies early
  finalization.
- Completed, completed early, canceled, or failed: `New Mission`.

Status controls are not overloaded as cancel/stop buttons. Actions invalid for the
current backend state are hidden. Each action is disabled only for its pending request
or when unavailable. Preview and time-lapse remain independent and may both be active.
Controls shall be restored and synchronized from polled backend state rather than local
inference.

## 6. Camera tab

Display:

- Camera detected
- Camera model
- Camera state
- Current configured mode
- Current resolution
- Preview status

## 7. Image tab

Operational controls:

- Width
- Height
- File format
- JPEG quality
- Capture Still

Settings shall be loaded from the backend and saved through the backend.
Capture Still shall use the displayed Exposure Time from Capture Settings. Zero preserves automatic
exposure; a positive value applies manual exposure only for that still and restores normal preview
exposure afterward.

## 8. Orientation tab

Operational controls:

- Rotation selector: 0, 90, 180, 270
- Horizontal mirror
- Vertical mirror

Changes shall affect both preview and captured output.

The UI shall not simulate orientation solely with CSS.

## 9. Capture Settings tab

Operational controls:

- Interval in seconds
- Exposure Time in seconds (`0 = Auto`), shared by still and time-lapse capture
- Mission Duration as whole Hours and Minutes
- Fixed lens focal-length helper: 6, 8, 12, 16, or 25 mm
- Start with Now, Delay or Time of Day on the Raspberry Pi clock
- Start Time-lapse
- Stop Time-lapse

Operational status:

- Job state
- Frames captured
- Calculated total frames
- Live estimated requested mission duration
- Live estimated rendered duration at the configured planning frame rate
- Elapsed time
- Remaining Time
- Estimated Completion Time (ETA), formatted in browser-local time
- Destination folder
- Last captured frame time
- Scheduled start time
- Live scheduled-start countdown
- Raspberry Pi timezone name and UTC offset

Unavailable remaining time or ETA is displayed as an em dash. Stopping and completed
jobs display zero remaining time; stopping, completed, cancelled, failed, and
not-started jobs have no ETA. The authoritative scheduled stop remains visible for
audit after an early stop.

The interval/exposure relationship is a time-lapse execution rule, not a general settings or still
capture rule. Saving Capture Settings shall allow Exposure Time to exceed Capture Interval. When
the operator attempts to begin or schedule a time-lapse with that relationship invalid, the form
shall display `Timelapse Capture Interval must be greater than or equal to Exposure Time.` The
focal-length helper displays `500 / (5.6 × focal length)` seconds as an informational star-trail
guideline and never blocks a longer exposure. TODO: replace it with an IMX477-specific model in a
later sprint.

Hours must be a whole number zero or greater, minutes must be a whole number from 0 to
59, and total Mission Duration must be greater than zero. Capture Interval must be
greater than zero and Exposure Time must be zero or greater. Frame count is read-only and
calculated by the backend as `max(1, floor(duration seconds / interval seconds))`.
Estimates update on input without saving. The configured 10 fps planning rate remains a
legacy rendered-duration estimate; automatic preview encoding uses a fixed 30 fps.

Start offers **Now**, **Delay** in hours and minutes and **Time of Day** to the minute.
For scheduled choices, show anticipated Pi-local start and finish with zone and Today
or Tomorrow (a date for later days). Set saves the choice. Verify the saved plan before
Begin Timelapse fixes a single window. Show Cancel Scheduled Mission and a live
`HH:MM:SS` countdown from the Pi's remaining seconds, using monotonic ticks between
polls. Show Starting… at zero and refresh status. The Pi starts capture autonomously.
Restore the same armed timestamps across refreshes and clients.

## 10. Storage Status pane

Display:

- Storage path
- Total space
- Used space
- Free space
- Percent used
- Warning state

A horizontal utilization bar is acceptable.

The display shall update automatically.

## 11. System Status pane

Display:

- Hostname
- Uptime
- CPU temperature
- CPU usage
- Memory usage
- Disk usage
- Camera service state
- Application version
- Raspberry Pi power status
- Raspberry Pi throttling history

Warnings shall be visually distinct but not alarming when the condition is historical rather than current.

## 12. Log pane

Display each entry with:

- Timestamp
- Severity
- Source
- Message

The pane shall:

- Auto-refresh
- Show newest entries clearly
- Support scrolling
- Preserve readability during frequent updates
- Provide a Clear View control
- Avoid deleting the persistent log unless explicitly implemented
- Make scheduled, started, canceled, stopped, completed, and failed mission events easy to identify
- Identify successful user-stopped missions as completed early during finalization and
  on their generated Library video cards

## 12.1 Media Library page

The Media Library is linked from the control page and displays completed still JPEGs and
generated timelapse preview MP4s newest first. Every card has a visible **Still** or
**Video** indicator and a prominent creation/capture timestamp.

Still cards retain:

- Thumbnail
- Exposure Time in compact seconds-oriented notation
- Resolution
- File size
- Download Original action
- Delete action

The card does not display the filename. A compact manual-exposure badge may be placed over the
thumbnail when it improves scanability without obscuring image evaluation; automatic exposures
remain badge-free.

Delete requires a native browser confirmation before sending the API request. Downloads
return the original file.

Video cards include:

- A useful timelapse-preview title
- Creation date/time
- 1920 × 1080 resolution and file size
- A native HTML5 video player with controls and `preload=none`
- Download Preview

The page provides no editing, zooming, annotation, or custom still viewer, and it does
not mix individual time-lapse frames into the Library.

## 13. Interaction behavior

The frontend shall:

- Poll operational state at a reasonable interval
- Treat backend state as authoritative
- Survive page refresh
- Restore the display from backend state
- Show pending states while requests are active
- Show clear success and error messages
- Prevent duplicate button submissions
- Render `recovering_camera` as an amber transient state with the current attempt count
- Preserve the red failed mission state while showing whether a partial preview is being
  generated or is available in the Library

Polling every one or two seconds is acceptable for v0.1.

WebSockets are not required.

## 14. Responsive behavior

### Desktop and tablet landscape

- Preview should remain prominent
- Status and control panes may appear beside the preview
- Logs may appear below or in a dedicated lower pane

### Tablet portrait and phone

- Preview should appear first
- Controls should use large touch targets
- Tabs or accordion panels may stack vertically
- No function shall depend on hover
- Horizontal scrolling should be avoided

## 15. Accessibility and usability

- Buttons shall have clear labels
- Form controls shall have visible labels
- Status shall not be communicated only by color
- Contrast shall be sufficient
- Touch controls shall be comfortably sized
- Error messages shall describe the corrective action when possible

## 15.1 State and action colors

- Green: connected, healthy, or completed.
- Amber: scheduled, waiting, or caution.
- Blue: running, active, or informational.
- Neutral gray: idle or unavailable without fault.
- Bright/muted red: bright red is reserved for faults; normal preview-start, stop,
  cancellation, deletion, and destructive actions use shared muted-red variables.

Hover, active, keyboard focus, and disabled states shall remain visually distinct. The
header mission badge, Mission card, Capture Settings card, and primary status area use
the same mission-state mapping and visible text so state is never conveyed by color alone.

## 16. Initial visual direction


## Reference mockup

The primary visual reference for the cameraQ v0.1 interface is:

`docs/assets/cameraqUI.png`

Use this mockup to guide:

* Overall page layout
* Preview size and prominence
* Panel hierarchy
* Tab placement
* Control grouping
* Information density
* Dark technical appearance
* Status presentation
* Spacing and alignment

The mockup is directional rather than a pixel-perfect requirement.

Preserve the documented functionality, responsive behavior, accessibility, and backend-driven state even where the implementation must differ from the image.

All controls shown in the implemented v0.1 interface must be operational. Do not create decorative controls or inactive placeholders merely to match the mockup.


Use a restrained dark interface with:

- Dark charcoal background
- Slightly lighter panels
- Thin borders
- Clear typography
- Limited accent color
- Small status badges
- Technical instrument-panel character

Do not spend implementation effort on elaborate animation, custom icon systems, or visual effects in v0.1.
