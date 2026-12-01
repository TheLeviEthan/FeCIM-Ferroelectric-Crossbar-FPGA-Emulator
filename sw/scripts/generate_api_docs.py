"""
Generates Markdown API reference documentation from docstrings in sw/fecim.

Run to Test:
- python3 sw/scripts/generate_api_docs.py --pkg-dir sw/fecim --out-dir docs/api
- ls -la docs docs/api
"""

from __future__ import annotations

import argparse
import ast
from pathlib import Path
from typing import List


def _format_arg(arg: ast.arg) -> str:
    if arg.annotation is not None:
        return f"{arg.arg}: {ast.unparse(arg.annotation)}"
    return arg.arg


def _format_signature(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    args_parts: List[str] = []
    posonly = getattr(fn.args, "posonlyargs", [])
    for a in posonly:
        args_parts.append(_format_arg(a))
    if posonly:
        args_parts.append("/")

    regular = fn.args.args
    defaults = fn.args.defaults
    num_no_default = len(regular) - len(defaults)
    for idx, a in enumerate(regular):
        rendered = _format_arg(a)
        if idx >= num_no_default:
            rendered += f" = {ast.unparse(defaults[idx - num_no_default])}"
        args_parts.append(rendered)

    if fn.args.vararg is not None:
        args_parts.append(f"*{_format_arg(fn.args.vararg)}")
    elif fn.args.kwonlyargs:
        args_parts.append("*")

    for kw, default in zip(fn.args.kwonlyargs, fn.args.kw_defaults):
        rendered = _format_arg(kw)
        if default is not None:
            rendered += f" = {ast.unparse(default)}"
        args_parts.append(rendered)

    if fn.args.kwarg is not None:
        args_parts.append(f"**{_format_arg(fn.args.kwarg)}")

    ret = f" -> {ast.unparse(fn.returns)}" if fn.returns is not None else ""
    return f"def {fn.name}({', '.join(args_parts)}){ret}"


def render_module_doc(py_path: Path, pkg_root: Path) -> str:
    """Renders Markdown API documentation for a single Python module file."""
    rel = py_path.relative_to(pkg_root).with_suffix("")
    mod_name = "fecim." + ".".join(rel.parts) if rel.parts != ("__init__",) else "fecim"
    tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
    mod_doc = (ast.get_docstring(tree) or "").strip()

    lines: List[str] = [f"# `{mod_name}`", ""]
    if mod_doc:
        lines.extend([mod_doc, ""])

    top_funcs = [
        n
        for n in tree.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith("_")
    ]
    classes = [n for n in tree.body if isinstance(n, ast.ClassDef) and not n.name.startswith("_")]

    if top_funcs:
        lines.extend(["## Functions", ""])
        for fn in top_funcs:
            doc = (ast.get_docstring(fn) or "No docstring provided.").strip()
            lines.extend([f"### `{fn.name}`", "", "```python", _format_signature(fn), "```", "", doc, ""])

    if classes:
        lines.extend(["## Classes", ""])
        for cls in classes:
            doc = (ast.get_docstring(cls) or "No docstring provided.").strip()
            bases = [ast.unparse(b) for b in cls.bases]
            header = f"class {cls.name}({', '.join(bases)})" if bases else f"class {cls.name}"
            lines.extend([f"### `{cls.name}`", "", "```python", header, "```", "", doc, ""])
            methods = [
                m
                for m in cls.body
                if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
                and (not m.name.startswith("_") or m.name == "__init__")
            ]
            for m in methods:
                mdoc = (ast.get_docstring(m) or "").strip()
                lines.append(f"- `{_format_signature(m)}`" + (f": {mdoc}" if mdoc else ""))
            if methods:
                lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def generate_api_reference(pkg_dir: Path, out_dir: Path) -> Path:
    """Generates per-module docs and docs/api/index.md."""
    out_dir.mkdir(parents=True, exist_ok=True)
    py_files = sorted(p for p in pkg_dir.rglob("*.py") if not p.name.startswith("test_"))

    index_entries: List[str] = [
        "# FeCIM API Reference",
        "",
        "Generated from module, class, and function docstrings.",
        "",
        "## Modules",
        "",
    ]
    for py_file in py_files:
        rel = py_file.relative_to(pkg_dir).with_suffix("")
        mod_label = "fecim" if rel.parts == ("__init__",) else "fecim." + ".".join(rel.parts)
        target_name = ("fecim" if rel.parts == ("__init__",) else "fecim_" + "_".join(rel.parts)) + ".md"
        (out_dir / target_name).write_text(render_module_doc(py_file, pkg_dir), encoding="utf-8")
        index_entries.append(f"- [`{mod_label}`]({target_name})")

    index_path = out_dir / "index.md"
    index_path.write_text("\n".join(index_entries) + "\n", encoding="utf-8")
    return index_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate API reference Markdown docs from fecim docstrings")
    parser.add_argument("--pkg-dir", type=Path, default=Path("sw/fecim"))
    parser.add_argument("--out-dir", type=Path, default=Path("docs/api"))
    args = parser.parse_args()

    idx = generate_api_reference(args.pkg_dir, args.out_dir)
    print(f"Wrote API reference index: {idx}")


if __name__ == "__main__":
    main()