from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _camel_case(element_id: str) -> str:
    return re.sub(r"-([a-z])", lambda match: match.group(1).upper(), element_id)


@pytest.mark.parametrize(
    ("javascript_path", "template_path"),
    [
        ("src/cameraq/static/app.js", "src/cameraq/templates/index.html"),
        ("src/cameraq/static/settings.js", "src/cameraq/templates/settings.html"),
    ],
)
def test_cached_ui_references_are_present_in_the_template(
    javascript_path: str,
    template_path: str,
) -> None:
    javascript = (PROJECT_ROOT / javascript_path).read_text(
        encoding="utf-8"
    )
    html = (PROJECT_ROOT / template_path).read_text(
        encoding="utf-8"
    )
    ui_references = set(
        re.findall(r"\bui\.([A-Za-z_][A-Za-z0-9_$]*)", javascript)
    )
    template_references = {
        _camel_case(element_id)
        for element_id in re.findall(r'\bid="([^"]+)"', html)
    }

    assert ui_references <= template_references


def test_direct_dom_references_are_present_in_the_library_template() -> None:
    javascript = (PROJECT_ROOT / "src/cameraq/static/library.js").read_text(
        encoding="utf-8"
    )
    html = (PROJECT_ROOT / "src/cameraq/templates/library.html").read_text(
        encoding="utf-8"
    )
    referenced_ids = set(
        re.findall(r'document\.getElementById\("([^"]+)"\)', javascript)
    )
    template_ids = set(re.findall(r'\bid="([^"]+)"', html))

    assert referenced_ids <= template_ids


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is unavailable")
def test_control_ui_mission_state_regressions() -> None:
    result = subprocess.run(
        ["node", "--test", str(PROJECT_ROOT / "tests/ui_state.test.js")],
        cwd=PROJECT_ROOT,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stdout + result.stderr
