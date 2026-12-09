"""Start Crosscheck:  python -m crosscheck   (or the "crosscheck" command)."""
import sys

from . import __version__, config

USAGE = """usage: crosscheck            start the app (settings come from .env or the environment)
       crosscheck --version  print the version

Settings: ANTHROPIC_API_KEY, CROSSCHECK_DATA_DIR, CROSSCHECK_HOST, CROSSCHECK_PORT,
CROSSCHECK_COMPANY_NAME. See .env.example and README.md."""


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args:
        print(__version__ if args[0] in ("--version", "-V") else USAGE)
        return
    import uvicorn
    print(f"Crosscheck {__version__}")
    print(f"Data folder: {config.DATA_DIR}")
    shown = "localhost" if config.HOST in ("127.0.0.1", "0.0.0.0") else config.HOST
    print(f"Open http://{shown}:{config.PORT} in your browser. Press Ctrl+C to stop.")
    uvicorn.run("crosscheck.app:app", host=config.HOST, port=config.PORT)


if __name__ == "__main__":
    main()
