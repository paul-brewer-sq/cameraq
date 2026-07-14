# cameraQ

cameraQ is an open-source Raspberry Pi imaging appliance for field photography, time-lapse, astronomy, wildlife, and future UAV applications.

The first release focuses on a small, complete vertical slice:

- Browser-based live preview
- Start and stop preview
- Still-image capture
- Simple time-lapse capture
- Camera, image, orientation, capture, storage, system, and log panels
- Operational system and storage status
- Clear application logging
- Local storage in mission-oriented folders

cameraQ is intended to run directly on Raspberry Pi hardware and be controlled from a browser on a laptop, tablet, or phone.

## Initial technology stack

- Raspberry Pi OS
- Python 3
- Picamera2
- Flask
- Vanilla HTML, CSS, and JavaScript
- JSON configuration
- Local filesystem storage
- No frontend build chain
- No database
- No Docker
- No OpenCV in v0.1

## Product principle

cameraQ is a camera appliance, not merely a web page attached to a camera.

The backend owns camera state, capture jobs, storage, configuration, system monitoring, and logs. The browser is a client of those services.

## Repository layout

```text
cameraq/
├── README.md
├── docs/
│   ├── product-definition.md
│   ├── v0.1-requirements.md
│   ├── architecture.md
│   ├── ui-specification.md
│   ├── api-contract.md
│   └── development-guidelines.md
└── prompts/
    └── 001-bootstrap-v0.1.md
```

## v0.1 success criteria

A user can:

1. Boot the Raspberry Pi.
2. Start cameraQ with one command.
3. Open the cameraQ browser interface.
4. See camera, storage, and system status.
5. Start and stop live preview.
6. Adjust orientation and image settings.
7. Capture a still image.
8. Configure and run a simple time-lapse.
9. Monitor capture progress and logs.
10. Find captured media in a clearly named mission folder.

## Naming

- Product display name: **cameraQ**
- Repository name: `cameraq`
- Python package name: `cameraq`
- Default hostname: `cameraq`
