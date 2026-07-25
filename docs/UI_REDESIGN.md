# cameraQ UI Redesign Specification

**Status:** Approved Design Target\
**Audience:** Codex / Contributors\
**Reference Mockup:** `docs/assets/cameraQ_UI.png`

## Objective

Redesign the cameraQ web interface from an engineering-oriented
dashboard into a polished imaging appliance while preserving existing
backend functionality and APIs.

The attached mockup in `docs/assets/cameraQ_UI.png` is the authoritative
visual reference. The implementation should faithfully follow its
layout, spacing, typography, and overall interaction model.

## Product Philosophy

cameraQ is not intended to feel like a Raspberry Pi project. It should
feel like a dedicated field imaging appliance.

The UI should emphasize:

-   Capture first.
-   Status at a glance.
-   Minimal cognitive load.
-   Excellent tablet and desktop usability.
-   Reliable unattended operation.

The operator should immediately know:

-   Is the system healthy?
-   Is a mission running?
-   What should I do next?

## Current State

The existing implementation exposes nearly all camera controls and
engineering information simultaneously.

While functional, it:

-   feels like an engineering console,
-   spreads important information across many panels,
-   gives equal weight to primary and secondary tasks.

## Target Experience

The new UI should be calm, clean and appliance-like.

The user journey should be:

1.  Verify health.
2.  View the live preview.
3.  Configure capture.
4.  Start capture.
5.  Monitor progress.
6.  Retrieve results from the Library.

## Primary Layout

### Header

Include:

-   cameraQ branding
-   Connected
-   Ready
-   Mission status
-   System health
-   Library
-   Settings
-   Help

### Live Preview

The preview is the primary visual element.

Display:

-   LIVE indicator
-   Capture resolution
-   JPEG quality
-   Overlay controls
-   Refresh control

### Primary Actions

Large buttons directly beneath preview:

-   Start / Stop Preview
-   Capture Still
-   Begin Timelapse

These are the three primary workflows.

### Capture Status

Simplify the current mission panel.

Idle state should simply report Idle.

Running state should display:

-   elapsed
-   remaining
-   ETA
-   progress
-   frame count

### System Status

Present appliance health using simple cards and progress indicators.

Include:

-   Storage
-   CPU temperature
-   Battery
-   Power source

Avoid engineering tables.

### Capture Settings

Main screen should expose only commonly-used controls:

-   Exposure
-   Interval
-   Duration
-   Scheduled start

Move advanced configuration into Settings.

### Log

Move log to the bottom of the page.

Reduce visual prominence.

Display only recent messages.

## Library

Create a dedicated Library experience for browsing:

-   Still captures
-   Timelapses
-   Generated MP4s

The user should never need to use SSH to retrieve media.

## Settings

Move infrequently-used configuration here:

-   Camera configuration
-   Network
-   Storage
-   Diagnostics
-   Orientation
-   Image quality
-   Developer options

## Responsive Requirements

Support:

-   Desktop Chrome
-   Desktop Firefox
-   Safari
-   iPad landscape
-   Portable HDMI monitor connected to the Pi

## Implementation Constraints

-   Preserve existing backend APIs whenever practical.
-   Minimize changes to Flask endpoints.
-   Prefer HTML/CSS/JavaScript changes over backend redesign.
-   Maintain existing capture functionality.

## Acceptance Criteria

The finished interface should:

-   Closely match `docs/assets/cameraQ_UI.png`.
-   Feel like a commercial imaging appliance.
-   Make live preview the visual focus.
-   Make the three primary capture actions immediately obvious.
-   Surface health information at a glance.
-   Hide engineering complexity behind Settings.

If a new user can begin a timelapse without reading documentation, the
redesign has achieved its goal.
