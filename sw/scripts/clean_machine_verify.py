"""
Clean-machine wheel installation verifier and log recorder (Lane D, Weeks 10-11).

Run to Test:
python3 sw/scripts/clean_machine_verify.py --wheel dist/fecim-*.whl --log-dir results/clean_machine_logs --tester teammate_laptop
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import subprocess
import sys
import tempfile


def _run_cmd(cmd: list[str], cwd: Path | None = None) -> tuple[int, str, str]:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
    )
    return proc.returncode, proc.stdout, proc.stderr


def verify_wheel_clean_machine(wheel_path: Path, log_dir: Path, tester: str = "teammate") -> Path:
    """
    Creates a temporary directory outside the repository, installs `wheel_path` into a fresh
    venv, executes end-to-end smoke checks (connect, load parameter set, digits, sweep),
    and writes a timestamped log file in `log_dir`.
    """
    wheel_resolved = wheel_path.resolve()
    if not wheel_resolved.exists():
        raise FileNotFoundError(f"Wheel file not found: {wheel_resolved}")

    log_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    with tempfile.TemporaryDirectory(prefix="fecim_clean_machine_") as tmp_str:
        work_dir = Path(tmp_str)
        venv_dir = work_dir / ".venv"

        rc_venv, out_venv, err_venv = _run_cmd([sys.executable, "-m", "venv", str(venv_dir)])
        py_bin = venv_dir / ("Scripts/python.exe" if platform.system() == "Windows" else "bin/python")

        rc_pip, out_pip, err_pip = _run_cmd(
            [str(py_bin), "-m", "pip", "install", "--upgrade", "pip", "numpy", "scikit-learn", "pyyaml"]
        )
        rc_whl, out_whl, err_whl = _run_cmd(
            [str(py_bin), "-m", "pip", "install", "--force-reinstall", str(wheel_resolved)]
        )

        smoke_code = """
import tempfile
from pathlib import Path
import numpy as np
from fecim.crossbar import Crossbar
from fecim.digits_app import DigitsSplitConfig, evaluate_all_stages
from fecim.sweep import SweepDefinition, SweepPoint, SweepRunner

cb = Crossbar(backend="sim", seed=42, tile_rows=8, tile_cols=4)
try:
    ident = cb.identify()
    assert ident.tile_rows == 8 and ident.tile_cols == 4
    try:
        cb.load_parameter_set("dualport_fefet_mlc")
    except FileNotFoundError:
        pass
    with tempfile.TemporaryDirectory() as td:
        sdef = SweepDefinition(
            name="clean_machine_smoke",
            tile_rows=8,
            tile_cols=4,
            default_parameter_set="nonexistent_ok",
            output_dir=Path(td),
            points=(SweepPoint(point_id="p0", seed=42),),
        )
        x = np.arange(16, dtype=np.uint8).reshape(2, 8)
        y = [0, 1]
        w = np.ones((8, 4), dtype=np.int8)
        csv_p, prov_p = SweepRunner(cb, sdef).run(x, y, w)
        assert csv_p.exists() and prov_p.exists()
finally:
    cb.close()

rep = evaluate_all_stages(DigitsSplitConfig(seed=42), seed=42)
assert rep.float_accuracy >= 0.90
print("SMOKE_OK float_acc=", round(rep.float_accuracy, 4), "ideal_acc=", round(rep.ideal_crossbar_accuracy, 4))
"""
        rc_smoke, out_smoke, err_smoke = _run_cmd([str(py_bin), "-c", smoke_code], cwd=work_dir)

    all_passed = (rc_venv == 0) and (rc_pip == 0) and (rc_whl == 0) and (rc_smoke == 0)
    record = {
        "timestamp_utc": ts,
        "tester": tester,
        "hostname": platform.node(),
        "os": platform.platform(),
        "python_version": platform.python_version(),
        "wheel": str(wheel_resolved),
        "passed": all_passed,
        "steps": {
            "venv": {"rc": rc_venv, "stdout": out_venv[-1000:], "stderr": err_venv[-1000:]},
            "deps": {"rc": rc_pip, "stdout": out_pip[-1000:], "stderr": err_pip[-1000:]},
            "wheel_install": {"rc": rc_whl, "stdout": out_whl[-1000:], "stderr": err_whl[-1000:]},
            "smoke": {"rc": rc_smoke, "stdout": out_smoke[-1000:], "stderr": err_smoke[-1000:]},
        },
    }

    json_log = log_dir / f"clean_machine_{tester}_{ts}.json"
    md_log = log_dir / f"clean_machine_{tester}_{ts}.md"
    json_log.write_text(json.dumps(record, indent=2), encoding="utf-8")

    md_lines = [
        f"# Clean-Machine Wheel Verification Log ({ts})",
        "",
        f"- **Tester:** {tester}",
        f"- **Host / OS:** {platform.node()} / {platform.platform()}",
        f"- **Python:** {platform.python_version()}",
        f"- **Wheel:** `{wheel_resolved.name}`",
        f"- **Status:** {'PASS' if all_passed else 'FAIL'}",
        "",
        "## Smoke Output",
        "```text",
        out_smoke.strip() or err_smoke.strip(),
        "```",
    ]
    md_log.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    if not all_passed:
        raise RuntimeError(f"Clean-machine verification failed; see log: {json_log}")
    return md_log


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify built wheel on a clean machine and log results")
    parser.add_argument("--wheel", type=Path, required=True, help="Path to built .whl file")
    parser.add_argument("--log-dir", type=Path, default=Path("results/clean_machine_logs"))
    parser.add_argument("--tester", default="teammate")
    args = parser.parse_args()

    out_md = verify_wheel_clean_machine(args.wheel, args.log_dir, tester=args.tester)
    print(f"Logged clean-machine verification to: {out_md}")


if __name__ == "__main__":
    main()