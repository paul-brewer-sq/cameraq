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

- Instantiate Picamera2 once.
- Keep direct camera access inside the camera backend and service.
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

Log at minimum:

- Application startup
- Application shutdown
- Camera initialization
- Camera initialization failure
- Preview start and stop
- Still capture
- Time-lapse start
- Each captured time-lapse frame at an appropriate level
- Time-lapse stop, completion, cancellation, or failure
- Storage warnings
- Power and throttling warnings
- Configuration changes
- Unhandled exceptions

## 7. Testing

Provide focused tests for:

- Configuration validation
- Mission naming
- Unique filename generation
- Storage status
- Low-space warnings
- Orientation validation
- Time-lapse scheduler
- Job stop behavior
- API responses using the mock backend
- Application startup without a physical camera

Tests shall not require waiting through real capture intervals.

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
