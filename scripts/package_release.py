#!/usr/bin/env python3
"""
scripts/package_release.py -- Bitstream & Release Artifact Packaging Script (Task A9)

Collects:
  - Compiled bitstream (.sof and .pof if available)
  - Git commit hash & revision metadata
  - Fitter summary & Timing Analyzer summary
  - Replication guide & wiring diagrams
  - Checksums (SHA-256) for release verification

Outputs packaged bundle to release/ directory.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys


def get_git_commit() -> str:
    try:
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"]).decode("utf-8").strip()
        return commit
    except Exception:
        return "unknown"


def sha256_file(filepath: str) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def main():
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    release_dir = os.path.join(repo_root, "release")
    os.makedirs(release_dir, exist_ok=True)

    commit = get_git_commit()
    print(f"Packaging FeCIM Release for commit: {commit}")

    # Source files
    sof_src = os.path.join(repo_root, "quartus", "fecim", "output_files", "fecim.sof")
    fit_summary_src = os.path.join(repo_root, "quartus", "reports", "fecim.fit.summary")
    sta_summary_src = os.path.join(repo_root, "quartus", "reports", "fecim.sta.summary")

    # Release file destinations
    sof_dst = os.path.join(release_dir, "fecim_release_v02.sof")
    fit_summary_dst = os.path.join(release_dir, "fecim.fit.summary")
    sta_summary_dst = os.path.join(release_dir, "fecim.sta.summary")

    manifest = {
        "project": "FeCIM - Ferroelectric Crossbar FPGA Emulator",
        "release_version": "v0.2",
        "build_id": 2,
        "commit": commit,
        "target_device": "Intel MAX 10 10M50DAF484C7G (Terasic DE10-Lite)",
        "clock_frequency": "50.0 MHz",
        "num_lanes": 64,
        "tile_geometry": "128x128",
        "artifacts": {}
    }

    if os.path.exists(sof_src):
        shutil.copy2(sof_src, sof_dst)
        manifest["artifacts"]["fecim_release_v02.sof"] = {
            "sha256": sha256_file(sof_dst),
            "size_bytes": os.path.getsize(sof_dst)
        }
        print(f"Copied .sof -> {sof_dst}")
    else:
        print(f"WARNING: .sof not found at {sof_src}")

    if os.path.exists(fit_summary_src):
        shutil.copy2(fit_summary_src, fit_summary_dst)
        manifest["artifacts"]["fecim.fit.summary"] = {
            "sha256": sha256_file(fit_summary_dst)
        }

    if os.path.exists(sta_summary_src):
        shutil.copy2(sta_summary_src, sta_summary_dst)
        manifest["artifacts"]["fecim.sta.summary"] = {
            "sha256": sha256_file(sta_summary_dst)
        }

    # Write manifest
    manifest_path = os.path.join(release_dir, "release_manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    print(f"Release manifest written to {manifest_path}")

    # Write release checksums.txt
    checksums_path = os.path.join(release_dir, "checksums.txt")
    with open(checksums_path, "w", encoding="utf-8") as f:
        for fname, info in manifest["artifacts"].items():
            f.write(f"{info['sha256']}  {fname}\n")
    print(f"Release checksums written to {checksums_path}")
    print("Release packaging complete!")


if __name__ == "__main__":
    main()
