"""
Tests for clean-machine verification logging and docstring-driven API docs generation.

Run to Test:
- python3 -m build --wheel sw --outdir dist
- python3 -m pip install --break-system-packages --force-reinstall dist/*.whl
- python3 -c "import fecim; print(fecim.__file__)"
- PYTHONPATH=sw pytest -v sw/tests/test_wheel_and_docs.py
"""

from pathlib import Path
import sys

_SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from generate_api_docs import generate_api_reference


def test_generate_api_docs_creates_index_and_modules(tmp_path: Path):
    pkg_dir = Path(__file__).resolve().parents[1] / "fecim"
    out_dir = tmp_path / "api"
    index_path = generate_api_reference(pkg_dir, out_dir)

    assert index_path.exists()
    content = index_path.read_text(encoding="utf-8")
    assert "fecim.crossbar" in content
    assert "fecim.sweep" in content
    assert (out_dir / "fecim_crossbar.md").exists()


def test_user_guide_exists_and_covers_workflow():
    guide_path = Path(__file__).resolve().parents[2] / "docs" / "user-guide.md"
    assert guide_path.exists()
    text = guide_path.read_text(encoding="utf-8")
    for section in ("Install", "Connect", "Load a Parameter Set", "Run Digits Classification", "Run a Parameter Sweep"):
        assert section in text