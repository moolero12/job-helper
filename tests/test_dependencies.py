"""Pines de dependencias de ejecución (escenario 1)."""

import tomllib
from importlib.metadata import version
from pathlib import Path


def test_runtime_pins() -> None:
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    deps = dict(
        line.split("==", 1) for line in data["project"]["dependencies"] if "==" in line
    )
    assert deps == {
        "ipywidgets": "8.1.9",
        "jupyter": "1.1.1",
        "langgraph-checkpoint-sqlite": "3.1.3",
        "mem0ai": "2.2.1",
        "playwright": "1.65.2",
        "pydantic": "2.14.4",
        "pyyaml": "6.0.4",
    }
    assert version("jupyter") == "1.1.1"
    assert version("langgraph-checkpoint-sqlite") == "3.1.3"
    assert version("mem0ai") == "2.2.1"
    assert version("playwright") == "1.65.2"
    assert version("pydantic") == "2.14.4"
    assert version("PyYAML") == "6.0.4"

    dev = data["dependency-groups"]["dev"]
    assert "pyyaml" not in " ".join(dev).lower()
