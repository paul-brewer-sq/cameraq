# cameraQ Product Definition

## Product statement

cameraQ v0.1 is a self-contained Raspberry Pi camera appliance with a browser interface for live preview, still capture, orientation control, system monitoring, and simple time-lapse capture.

It is designed to operate directly on Raspberry Pi hardware in the field. The user interacts with cameraQ through a web browser from a laptop, tablet, or phone.

## Product goals

The initial release should be:

- Small enough to understand
- Complete enough to use
- Reliable on actual Raspberry Pi hardware
- Easy to start and stop
- Clear about camera and system state
- Structured for future expansion
- Free of unnecessary infrastructure

## Primary user journey

1. Power on cameraQ.
2. Open the browser interface.
3. Confirm that the camera is detected.
4. Review storage and system status.
5. Start live preview.
6. Set image and orientation options.
7. Capture a still image.
8. Configure capture interval, exposure, and mission duration; review the derived frame and video-duration estimates.
9. Start the time-lapse immediately or schedule it using Raspberry Pi local time.
10. Monitor scheduled local time/countdown, mission state, frame count, elapsed time, storage, and logs.
11. Stop the capture or allow it to finish and generate its 1080p preview.
12. Retrieve original still JPEGs or timelapse preview MP4s from the Media Library, or locate all mission media on disk.

## Product principles

### Build a camera appliance

cameraQ should behave like a dedicated imaging device. The browser is the control surface, while the Python backend owns the actual device state.

### Keep the backend authoritative

The browser may request actions, but the backend determines and reports the actual state of:

- Camera availability
- Preview
- Capture jobs
- Configuration
- Storage
- System health
- Logs

### Build a complete vertical slice

The first implementation should deliver working behavior end to end. It should not create a visually complete interface whose controls are mostly placeholders.

### Keep `main` demonstrable

The `main` branch should remain runnable and suitable for demonstration. New work should occur on a feature branch or development branch and be merged after hardware testing.

### Prefer explicit failure

If the camera cannot initialize, storage is unavailable, or a capture operation fails, cameraQ should report the problem clearly in both the interface and log.

## Initial operating assumptions

- One Raspberry Pi
- One supported Raspberry Pi camera
- One local user
- Local-network browser access
- Local filesystem storage
- No cloud dependency
- No user authentication in v0.1
- One active camera operation at a time
- Pi hardware is the primary execution environment

## Initial target devices

The interface should be usable from:

- MacBook browser
- iPad browser
- iPhone browser
- Browser viewed through Raspberry Pi Connect during development

## Future product directions

The architecture should leave room for, but not implement in v0.1:

- Video recording
- Video streaming
- Astronomy capture
- Production-quality 4K/native timelapse video assembly
- PTZ control
- Wildlife detection
- UAV telemetry
- Access-point mode
- Remote alerts
- Multiple cameras
- AI inference
- Environmental sensors
