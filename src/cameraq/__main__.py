from __future__ import annotations

import argparse
import signal
from pathlib import Path

from werkzeug.serving import run_simple

from cameraq.app import create_app, default_project_root
from cameraq.logging_service import configure_terminal_logging


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the cameraQ imaging appliance.")
    parser.add_argument("--mock", action="store_true", help="Use the explicit synthetic camera backend.")
    parser.add_argument("--host", default="0.0.0.0", help="Address to bind (default: 0.0.0.0).")
    parser.add_argument("--port", type=int, default=8080, help="Port to bind (default: 8080).")
    parser.add_argument("--config", type=Path, help="Path to a cameraQ JSON configuration file.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    root = default_project_root()
    config_path = args.config.resolve() if args.config else root / "config" / "cameraq.json"
    startup_logger = configure_terminal_logging().getChild("application")
    try:
        app = create_app(
            project_root=root,
            config_path=config_path,
            backend_override="mock" if args.mock else None,
        )
    except Exception:
        startup_logger.exception("Application startup failed.")
        raise SystemExit(1) from None
    runtime = app.extensions["cameraq_services"]

    def terminate(_signum, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, terminate)
    try:
        try:
            run_simple(
                args.host,
                args.port,
                app,
                use_reloader=False,
                threaded=True,
                use_debugger=False,
            )
        except KeyboardInterrupt:
            pass
        except Exception:
            runtime.logging.get_logger("application").exception("Application server failed.")
            raise SystemExit(1) from None
    finally:
        runtime.shutdown()


if __name__ == "__main__":
    main()
