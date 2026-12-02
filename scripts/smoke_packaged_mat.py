"""Check the packaged CLI on a small synthetic TDT MATLAB recording.

Pass the CLI invocation after this script. A packaged executable is one argument.
A source checkout can use ``python -m trial_cruncher.cli``.
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from scipy.io import savemat

STORE_NAME = "St1_"


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("Usage: smoke_packaged_mat.py CLI [ARG ...]")
    command = sys.argv[1:]
    if len(command) == 1:
        command = [str(Path(command[0]).resolve())]
    with tempfile.TemporaryDirectory(prefix="trial-cruncher-mat-smoke-") as temporary:
        directory = Path(temporary)
        source = directory / "synthetic.mat"
        savemat(
            source,
            {
                "data": {
                    "epocs": {
                        STORE_NAME: {
                            "onset": [1.0, 2.0],
                            "offset": [1.5, 2.5],
                            "data": [1.0, 0.0],
                        }
                    },
                    "info": {
                        "blockname": "synthetic",
                        "date": "2026-Jan-01",
                        "utcStartTime": "12:00:00",
                    },
                }
            },
        )
        inspected = subprocess.run(
            [*command, "--inspect-mat", str(source)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if inspected.returncode != 0:
            raise RuntimeError(
                f"Packaged MAT inspection failed ({inspected.returncode}): {inspected.stderr}"
            )
        inventory = json.loads(inspected.stdout)
        if STORE_NAME not in inventory["epocs"]:
            raise RuntimeError("Unexpected packaged MAT result.")
        missing = subprocess.run(
            [*command, "--inspect-mat", str(directory / "missing.mat")],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if missing.returncode != 1:
            raise RuntimeError(
                f"Missing MAT file returned {missing.returncode}, expected 1: {missing.stderr}"
            )


if __name__ == "__main__":
    main()
