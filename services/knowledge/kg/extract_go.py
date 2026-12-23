"""Go symbols, references and routes, via the goextract helper (go/ast)."""

import json
import os
import subprocess
from pathlib import Path

from .model import Code, Ref, Route, Symbol, service_of

SRC = Path(__file__).resolve().parent.parent / "goextract"
_built: Path | None = None


def binary() -> Path:
    """GOEXTRACT_BIN if set, else build the helper once per process."""
    global _built
    if os.getenv("GOEXTRACT_BIN"):
        return Path(os.environ["GOEXTRACT_BIN"])
    if _built is None:
        out = Path(os.getenv("TMPDIR", "/tmp")) / f"rootfix-goextract-{os.getuid()}"
        subprocess.run(["go", "build", "-o", str(out), "."], cwd=SRC, check=True)
        _built = out
    return _built


def extract(root: Path) -> Code:
    root = Path(root)
    if not any(root.rglob("*.go")):
        return Code()
    raw = json.loads(subprocess.run([str(binary()), str(root)], check=True, capture_output=True, text=True).stdout)
    return Code(
        symbols=[Symbol(s["id"], s["file"], s["name"], s["kind"], s["start"], s["end"], s.get("parent", ""))
                 for s in raw["symbols"]],
        refs=[Ref(r["src"], r["dst"], r["kind"]) for r in raw["refs"]],
        routes=[Route(r["handler"], service_of(r["handler"].split("::")[0]), r["method"], r["path"])
                for r in raw["routes"]],
    )
