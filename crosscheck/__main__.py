"""Start Crosscheck:  python -m crosscheck   (or the "crosscheck" command)."""
import uvicorn

from . import __version__, config


def main():
    print(f"Crosscheck {__version__}")
    print(f"Data folder: {config.DATA_DIR}")
    shown = "localhost" if config.HOST in ("127.0.0.1", "0.0.0.0") else config.HOST
    print(f"Open http://{shown}:{config.PORT} in your browser. Press Ctrl+C to stop.")
    uvicorn.run("crosscheck.app:app", host=config.HOST, port=config.PORT)


if __name__ == "__main__":
    main()
