import shutil
import subprocess
from pathlib import Path

import pytest


def test_dashboard_synthetic_states_and_actions():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for dashboard JavaScript tests")
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [
            node,
            str(root / "tests" / "unit" / "ui_operations.cjs"),
            str(root / "src" / "volleycuts" / "web" / "static" / "operations.js"),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_refresh_coordinator_deduplicates_and_invalidates():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for dashboard JavaScript tests")
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [
            node,
            str(root / "tests" / "unit" / "ui_coordinator.cjs"),
            str(root / "src" / "volleycuts" / "web" / "static" / "coordinator.js"),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_clip_library_synthetic_filters_actions_and_playback():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for clip library JavaScript tests")
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [
            node,
            str(root / "tests" / "unit" / "ui_clips.cjs"),
            str(root / "src" / "volleycuts" / "web" / "static" / "clips.js"),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_learning_memory_panel_trains_activates_and_reverts():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for learning memory JavaScript tests")
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [
            node,
            str(root / "tests" / "unit" / "ui_learning.cjs"),
            str(root / "src" / "volleycuts" / "web" / "static" / "learning.js"),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_automation_panel_explicit_controls_matches_and_recovery_states():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for automation panel JavaScript tests")
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [
            node,
            str(root / "tests/unit/ui_automation.cjs"),
            str(root / "src/volleycuts/web/static/automation.js"),
            str(root / "src/volleycuts/web/static/automation.html"),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_bot_panel_never_controls_modules_separately():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for bot UI tests")
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [
            node,
            str(root / "tests/unit/ui_bot.cjs"),
            str(root / "src/volleycuts/web/static/bot.js"),
            str(root / "src/volleycuts/web/static/bot.html"),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stderr
