#!/usr/bin/env python3
"""Suíte completa: cada tests/test_*.py em subprocesso isolado (stubs não vazam).

Uso: PYTHONDONTWRITEBYTECODE=1 python3 run_tests.py
"""
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main() -> int:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1",
               PYTHONPATH=f"{ROOT}:{ROOT / 'tests'}")
    total = failed = 0
    for path in sorted((ROOT / "tests").glob("test_*.py")):
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", f"tests.{path.stem}"],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
        out = proc.stdout + proc.stderr
        match = re.search(r"Ran (\d+) tests", out)
        count = int(match.group(1)) if match else 0
        total += count
        ok = proc.returncode == 0
        failed += 0 if ok else 1
        print(f"{'OK  ' if ok else 'FAIL'} {path.name}: {count} testes")
        if not ok:
            print(out[-3000:])
    print(f"\nTotal: {total} testes, {failed} arquivo(s) com falha")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
