"""Settings, read from environment variables.

A .env file in the current folder is read first, if there is one (see
.env.example). Values already set in the environment win over the file.

  ANTHROPIC_API_KEY        your own Anthropic API key (required to import or draft)
  CROSSCHECK_DATA_DIR      where your documents and database are kept
                           (default: a "crosscheck-data" folder in your home folder)
  CROSSCHECK_HOST          address to listen on (default 127.0.0.1: this computer only)
  CROSSCHECK_PORT          port (default 8000)
  CROSSCHECK_COMPANY_NAME  your company's name, used when drafting answers

The data folder holds, kept apart from the application code:
  documents/              original files, named by their SHA-256 fingerprint
  database/crosscheck.db  the SQLite database (records, evidence, reviews)
  processing/uploads/     dropped files waiting for an import to finish
  processing/model-cache/ saved model results, reused for identical requests
Questionnaire exports are downloaded by the browser and not kept here.
"""
import os
import pathlib


def _read_env_file(path):
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            os.environ[key] = value


_read_env_file(pathlib.Path.cwd() / ".env")

DATA_DIR = pathlib.Path(os.environ.get("CROSSCHECK_DATA_DIR") or pathlib.Path.home() / "crosscheck-data").expanduser().resolve()
HOST = os.environ.get("CROSSCHECK_HOST") or "127.0.0.1"
PORT = int(os.environ.get("CROSSCHECK_PORT") or 8000)
COMPANY_NAME = (os.environ.get("CROSSCHECK_COMPANY_NAME") or "").strip()
COMPANY = COMPANY_NAME or "our company"          # how prompts refer to you when no name is set
