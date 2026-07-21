class CameraQError(Exception):
    """An expected application error that can be returned through the API."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class ConfigurationError(CameraQError):
    def __init__(self, message: str) -> None:
        super().__init__("invalid_configuration", message, 400)


class StateConflictError(CameraQError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(code, message, 409)


class CameraUnavailableError(CameraQError):
    def __init__(self, message: str = "No supported camera is available.") -> None:
        super().__init__("camera_unavailable", message, 503)

