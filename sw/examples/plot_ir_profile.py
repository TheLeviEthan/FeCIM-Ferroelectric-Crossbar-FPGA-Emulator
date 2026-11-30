"""Generates and plots the IR attenuation profile for the presentation slides."""

from pathlib import Path
import numpy as np

from fecim.calibration import find_parameter_set_file, generate_ir_atten_profile, load_parameter_set_from_yaml


def build_profile_arrays(param_set_name: str = "dualport_fefet_mlc"):
    yaml_path = find_parameter_set_file(param_set_name)
    ps = load_parameter_set_from_yaml(yaml_path)
    q08_vals = generate_ir_atten_profile(
        num_rows=ps.tile_rows,
        alpha=ps.ir_drop.alpha,
        beta=ps.ir_drop.beta,
        min_atten_q0_8=ps.ir_drop.min_atten_q0_8,
        enabled=ps.ir_drop.enabled,
    )
    rows = np.arange(ps.tile_rows)
    gain_float = np.asarray(q08_vals, dtype=np.float64) / 255.0
    return ps, rows, np.asarray(q08_vals, dtype=np.int32), gain_float


def save_slide_plot(out_path: Path, param_set_name: str = "dualport_fefet_mlc") -> Path:
    ps, rows, q08_vals, gain_float = build_profile_arrays(param_set_name)
    try:
        import matplotlib.pyplot as plt
    except ImportError:
        out_path.write_text(
            f"parameter_set={ps.name}, rows={len(rows)}, min_q08={int(q08_vals.min())}, max_q08={int(q08_vals.max())}\n",
            encoding="utf-8",
        )
        return out_path

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.5, 4.2))
    fig.suptitle(f"FeCIM IR-Drop Attenuation Profile — {ps.name}", fontsize=13, fontweight="bold")

    ax1.plot(rows, q08_vals, color="#1f77b4", linewidth=2.0, label="Q0.8 code (0..255)")
    ax1.axhline(ps.ir_drop.min_atten_q0_8, color="#d62728", linestyle="--", linewidth=1.2, label="Min Q0.8 floor")
    ax1.set_title("WRITE_ATTEN Q0.8 Codes")
    ax1.set_xlabel("Crossbar Row Index")
    ax1.set_ylabel("Q0.8 Value (uint8)")
    ax1.set_ylim(0, 265)
    ax1.grid(True, alpha=0.3)
    ax1.legend(loc="lower left")

    ax2.plot(rows, gain_float, color="#2ca02c", linewidth=2.0, label="Effective gain (Q0.8 / 255)")
    ax2.set_title("Normalized Row Gain Factor")
    ax2.set_xlabel("Crossbar Row Index")
    ax2.set_ylabel("Attenuation Gain")
    ax2.set_ylim(0.0, 1.05)
    ax2.grid(True, alpha=0.3)
    ax2.legend(loc="lower left")

    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=200)
    plt.close(fig)
    return out_path


if __name__ == "__main__":
    dest = Path(__file__).resolve().parent / "ir_atten_profile.png"
    saved = save_slide_plot(dest)
    ps, _, q08, _ = build_profile_arrays()
    print(f"Saved IR profile plot to {saved} ({len(q08)} rows, range [{q08.min()}, {q08.max()}])")