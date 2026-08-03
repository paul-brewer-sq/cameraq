# cameraQ Development Guidelines

## 1. General approach

Build the smallest complete working product.

Do not create unnecessary abstractions, infrastructure, or dependencies.

Prefer code that is:

- Readable
- Testable
- Explicit
- Easy to run on a Raspberry Pi
- Easy to diagnose in the field

## 2. Required stack

- Python 3
- Picamera2
- Flask
- Vanilla JavaScript
- Plain CSS
- JSON configuration
- Local filesystem storage

## 3. Explicit exclusions for v0.1

Do not add:

- React
- Vue
- Angular
- TypeScript unless separately approved
- npm or a frontend build tool
- Docker
- Kubernetes
- Redis
- Celery
- SQL database
- OpenCV
- Cloud services
- Authentication
- WebSockets unless polling proves inadequate
- Microservices
- Complex plugin frameworks

## 4. Camera ownership

- Instantiate Picamera2 once per camera-worker generation. Restarting the complete
  worker is the intentional recovery boundary after a native hang.
- Keep direct camera access inside the camera backend and service.
- Keep Picamera2/libcamera inside the spawned camera-owner process so native calls can
  be terminated at a hard deadline.
- Do not instantiate Picamera2 inside API routes.
- Coordinate all camera operations through one service.
- Use explicit state and locking.

## 5. Error handling

- Do not silently catch exceptions.
- Log exceptions with context.
- Return clear API errors.
- Keep the application available when the camera is absent.
- Report unsupported Raspberry Pi-specific commands gracefully.
- Validate all user-provided settings.

## 6. Logging

Persistent and browser-visible logging remains enabled at `INFO` and above. Terminal
logging is reserved for `WARNING` and above, and routine Werkzeug access requests are
suppressed. Significant failures must retain their exception tracebacks.

Log at minimum:

- Application startup
- Application shutdown
- Camera initialization
- Camera initialization failure
- Preview start and stop
- Still capture
- Time-lapse start
- Time-lapse scheduling with the formatted local start time
- Scheduled-to-running transition and pre-start cancellation
- Each captured time-lapse frame at an appropriate level
- Time-lapse stop, completion, cancellation, or failure
- Preview encoding start, completion/failure, elapsed time, and output filename
- Storage warnings
- Power and throttling warnings
- Configuration changes
- Unhandled exceptions

## 7. Testing

Provide focused tests for:

- Configuration validation
- Mission hours/minutes conversion and automatic frame-count calculation
- Mission naming
- Unique filename generation
- Storage status
- Low-space warnings
- Orientation validation
- Time-lapse scheduler
- Job stop behavior
- Graceful early-stop finalization, in-flight frame completion, repeated-stop
  idempotency, zero/one-frame handling, and preview failure metadata
- Immediate and future scheduled mission starts
- Scheduled-to-running transition, cancellation, persistence, and duplicate prevention
- Backend clock data, browser countdown contract, refresh, and multi-client state
- State-driven action visibility and status-bar mission-state mapping
- Exposure interval validation and mission metadata
- Capture Library listing, original download, and confirmed-delete API behavior
- Preview-video command construction, metadata success/failure, missing ffmpeg,
  restart handling, serialization, and safe Library streaming/download
- API responses using the mock backend
- Application startup without a physical camera

Scheduled-time tests shall use the capture service's injectable clock and explicitly wake
the scheduler; the suite shall not wait for real-world appointment times.

Tests shall not require waiting through real capture intervals.

CLI tests shall mock system and network mutations. They shall verify command parsing,
operator help, health exit status, expected offline Field behavior, `cameraq-mode`
delegation, reconnect guidance, service readiness polling, journal arguments, safe Git
updates outside the checkout, and continued `python3 -m cameraq` startup.

## 8. Simulation mode

Provide a mock backend that:

- Reports a synthetic camera
- Produces a placeholder preview
- Creates simple dummy image files
- Supports still and time-lapse operations
- Makes frontend and API testing possible without hardware

The real Picamera2 backend shall remain the default on the Raspberry Pi.

## 9. Configuration and secrets

- Store normal application settings in JSON.
- Do not commit captured media.
- Do not commit logs.
- Do not commit local virtual environments.
- Do not introduce secrets in v0.1.
- Provide an example configuration when useful.

## 10. Git practices

- Keep commits focused.
- Preserve a runnable `main` branch.
- Do not commit generated media.
- Include a useful `.gitignore`.
- Explain material architectural changes in the commit message or documentation.
- Do not rewrite history after code has been pushed unless explicitly requested.

## 11. Documentation

Update documentation when behavior changes.

At minimum keep current:

- README
- Appliance CLI reference
- Requirements
- Architecture
- API contract
- UI specification
- Development guidelines

## 12. Definition of done for a feature

A feature is complete when:

- It works on the Raspberry Pi or in a justified mock mode
- It has clear error handling
- It is visible through the interface or API
- Relevant logs are generated
- Tests cover its non-hardware logic
- Documentation is updated
- The application still starts with one command
