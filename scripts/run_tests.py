"""Run the offline regression tests (no model calls, no API key, no charges).

    python scripts/run_tests.py            offline tests in tests/
    python scripts/run_tests.py --live     also the tests in tests/live/, which call
                                           the hosted model and cost money (opt-in)

Each test runs in its own process against a throwaway data folder.
"""
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent


def main():
    names = sorted(f"tests.{p.stem}" for p in (ROOT / "tests").glob("test_*.py"))
    if "--live" in sys.argv:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            sys.exit("--live needs ANTHROPIC_API_KEY: these tests call the hosted model and cost money.")
        names += sorted(f"tests.live.{p.stem}" for p in (ROOT / "tests" / "live").glob("test_*.py"))
    failed = []
    with tempfile.TemporaryDirectory(prefix="crosscheck-tests-") as scratch:
        env = {**os.environ, "CROSSCHECK_DATA_DIR": scratch, "PYTHONPATH": str(ROOT)}
        for name in names:
            run = subprocess.run([sys.executable, "-m", name], cwd=ROOT, env=env,
                                 capture_output=True, text=True, encoding="utf-8", errors="replace")
            last = (run.stdout.strip().splitlines() or [""])[-1]
            print(f"{'PASS' if run.returncode == 0 else 'FAIL'}  {name}  {last[:150]}")
            if run.returncode:
                failed.append(name)
                print((run.stdout + run.stderr)[-3000:])
    print(f"\n{len(names) - len(failed)} of {len(names)} test files passed.")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
