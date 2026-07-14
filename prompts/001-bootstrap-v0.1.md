# Codex Prompt 001: Bootstrap cameraQ v0.1

You are the lead software engineer for the open-source cameraQ project.

I am the product owner and hardware test engineer.

Before implementing anything:

1. Read every Markdown document in this repository, including README.md, all files under docs/, and all prompt documents.
2. Review the UI reference image in docs/assets/cameraqUI.png.
3. Inspect the current repository structure.
4. Inspect the Raspberry Pi environment, including:
   - Python version
   - Installed packages
   - Picamera2 availability
   - Flask availability
   - Camera hardware
5. Summarize your understanding of the product.
6. Present a proposed implementation plan for cameraQ v0.1.
7. Identify assumptions, technical risks, inconsistencies, or recommended architectural improvements.

Do not modify any files or write any code until I approve the implementation plan.


You are working in the public `cameraq` repository on a Raspberry Pi that has a supported Raspberry Pi camera attached.

Before changing files:

1. Read all Markdown files in the repository.
2. Inspect the current repository contents.
3. Inspect the installed Python version and available Picamera2 environment.
4. Present a concise implementation plan.
5. Identify assumptions and any likely hardware-specific risks.
6. Do not begin editing until the plan is internally consistent with the repository documents.

## Objective

Build the smallest complete vertical slice of cameraQ v0.1.

The result must be a locally hosted Raspberry Pi camera appliance with:

- Vanilla JavaScript browser interface
- Python and Flask backend
- Picamera2 camera backend
- Browser-based preview that can be started and stopped
- Still-image capture
- Simple time-lapse capture
- Operational Camera tab
- Operational Image tab
- Operational Orientation tab
- Operational Capture Settings pane
- Operational Storage Status pane
- Operational System Status pane
- Operational Log pane
- Persistent JSON configuration
- Mission-oriented storage
- Mock camera mode for non-hardware testing
- One-command startup

## Required implementation constraints

- Use Python 3.
- Use Flask.
- Use Picamera2.
- Use vanilla HTML, CSS, and JavaScript.
- Do not use React, Vue, Angular, or another frontend framework.
- Do not require Node or an npm build process.
- Do not use Docker.
- Do not use a database.
- Do not use OpenCV.
- Do not add cloud dependencies.
- Do not add authentication.
- Do not add WebSockets unless polling cannot satisfy the documented requirements.
- Do not implement out-of-scope roadmap features.

## Product behavior

The application must remain available even if the camera is absent.

The backend must own and report the authoritative state.

Only one component may instantiate and control Picamera2.

The browser must not infer camera or time-lapse state.

Page refresh must not stop an active time-lapse.

Long-running capture work must not block HTTP requests.

Orientation must affect preview and saved images, not merely browser CSS.

## Initial state model

Camera state:

- unavailable
- idle
- previewing
- capturing_still
- timelapse_running
- error

Time-lapse state:

- not_started
- running
- stopping
- completed
- cancelled
- failed

## Initial implementation expectations

Create a clean Python package and repository structure consistent with `docs/architecture.md`.

Provide:

- `pyproject.toml`
- `.gitignore`
- Default JSON configuration
- One-command startup using `python -m cameraq`
- Optional `run-cameraq.sh`
- Flask application
- REST API
- Static frontend
- Picamera2 backend
- Mock backend
- Camera service
- Time-lapse worker
- Storage service
- System status service
- Persistent logging
- Tests for non-hardware logic
- Updated README with exact install and run instructions

## Preview

Implement a browser-based preview.

MJPEG is acceptable for v0.1.

The preview must:

- Start and stop through the interface
- Display camera state
- Avoid a Qt or desktop preview dependency
- Recover cleanly from a browser refresh
- Avoid multiple camera instances

## Still capture

Implement one-button still capture.

The capture must:

- Use current image and orientation settings
- Save into a mission directory
- Use a unique filename
- Be logged
- Return the saved path through the API

## Time-lapse

Implement:

- Interval in seconds
- Frame count
- Start
- Stop
- Progress
- Elapsed time
- Last frame time
- Destination folder

A simple worker thread with locking and a stop event is acceptable.

## Status panes

Storage Status must report:

- Path
- Total
- Used
- Free
- Percent used
- Warning state

System Status must report:

- Hostname
- Uptime
- CPU temperature
- CPU usage
- Memory usage
- Disk usage
- Application version
- Camera service state
- Raspberry Pi power and throttling status when available

Log pane must report:

- Timestamp
- Severity
- Source
- Message

## UI

Use the visual direction in `docs/ui-specification.md`.

The UI should feel like a dedicated technical imaging appliance.

Do not spend substantial effort on animation or decoration.

All documented controls in v0.1 must be operational.

## UI reference image

Before implementing the frontend, review:

`docs/assets/cameraqUI.png`

Use the image as the primary visual reference for:

* Overall composition
* Preview prominence
* Header treatment
* Tab organization
* Control placement
* Storage and system status presentation
* Log-pane placement
* Dark instrument-panel look and feel
* Relative spacing and visual density

The image is a design reference, not a pixel-perfect specification.

Do not sacrifice responsive behavior, accessibility, operational clarity, or documented requirements in order to reproduce the image exactly.

Do not create nonfunctional controls to imitate the mockup. Every control included in the v0.1 interface must either work or be omitted.

Where the image and the written requirements differ, follow the written requirements while preserving the image’s general visual language.





## Validation

After implementation:

1. Run the test suite.
2. Run the application in mock mode.
3. Verify each API endpoint.
4. Verify the browser loads and status polling works.
5. On the Raspberry Pi, run in real camera mode.
6. Verify preview start and stop.
7. Capture a still.
8. Run a short three-frame time-lapse.
9. Verify files and mission metadata.
10. Verify clean shutdown.
11. Report all commands used.
12. Report any remaining limitations or hardware-specific concerns.

## Working style


If you believe the current requirements or architecture can be materially improved, explain why and recommend the changes before implementation.

Do not blindly follow requirements that you believe are technically unsound. Instead, explain the tradeoffs and recommend the best long-term solution for the project.


Make focused, understandable changes.

Do not overengineer.

When a choice is ambiguous, prefer the simplest implementation that satisfies the current documents.

Do not expand the roadmap during this task.



After reviewing the repository, assign yourself a confidence score from 0–100% that you can successfully implement cameraQ v0.1.

If your confidence is below 90%, identify exactly what additional information or clarification you need before implementation.


Think like the long-term maintainer of this project.

If you expect cameraQ to become a five-year open-source project, what would you change now—before any significant code exists—to improve maintainability, simplicity, reliability, or extensibility?

Recommend changes now while they are inexpensive to make.




