"""Build the release downloads from the committed tree (not the working folder).

    python scripts/build_release.py [git ref, default HEAD]

Writes to release/ (not tracked):
  crosscheck-<version>.zip              the application: explicit list below, nothing else
  crosscheck-<version>.zip.sha256
  crosscheck-sample-data-<version>.zip  optional fictional sample documents
  crosscheck-sample-data-<version>.zip.sha256

Reproducible: files are read from git at the given ref, written in a fixed order
with fixed timestamps and permissions, so the same ref gives the same bytes.
"""
import hashlib
import pathlib
import subprocess
import sys
import tomllib
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
REF = sys.argv[1] if len(sys.argv) > 1 else "HEAD"
STAMP = (2026, 1, 1, 0, 0, 0)

# The application download: exactly these, plus every tracked file under crosscheck/.
APP_FILES = ["README.md", "pyproject.toml", "Dockerfile", "compose.yaml", ".env.example",
             ".dockerignore", "docs/TECHNICAL_GUIDE.md"]
APP_TREES = ["crosscheck/"]
OPTIONAL = ["LICENSE"]                                       # included if the repository has one
SAMPLE_FILES = ["scripts/sample_data/README.txt", "tests/fixtures/sample_drop.zip"]
SAMPLE_TREES = ["scripts/sample_data/"]


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True).stdout


def tracked(prefix):
    return sorted(p for p in git("ls-tree", "-r", "--name-only", REF, "--", prefix).decode().splitlines())


def write_zip(path, top, members):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for arc, src in sorted(members.items()):
            info = zipfile.ZipInfo(f"{top}/{arc}", STAMP)
            info.external_attr = 0o644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, git("show", f"{REF}:{src}"))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    path.with_name(path.name + ".sha256").write_text(f"{digest}  {path.name}\n", encoding="utf-8")
    print(f"{path.name}  {len(members)} files  {path.stat().st_size:,} bytes  sha256 {digest}")


def main():
    version = tomllib.loads(git("show", f"{REF}:pyproject.toml").decode())["project"]["version"]
    out = ROOT / "release"
    out.mkdir(exist_ok=True)
    present = set(git("ls-tree", "-r", "--name-only", REF).decode().splitlines())

    app = {f: f for f in APP_FILES}
    app.update({f: f for f in OPTIONAL if f in present})
    for tree in APP_TREES:
        app.update({f: f for f in tracked(tree)})
    missing = [f for f in app if f not in present]
    if missing:
        sys.exit(f"not committed at {REF}: {missing}")
    write_zip(out / f"crosscheck-{version}.zip", f"crosscheck-{version}", app)

    sample = {pathlib.PurePosixPath(f).name: f for f in SAMPLE_FILES}
    for tree in SAMPLE_TREES:
        sample.update({pathlib.PurePosixPath(f).name: f for f in tracked(tree)})
    write_zip(out / f"crosscheck-sample-data-{version}.zip", f"crosscheck-sample-data-{version}", sample)


if __name__ == "__main__":
    main()
