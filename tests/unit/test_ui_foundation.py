from dataclasses import replace
from html.parser import HTMLParser
from pathlib import Path

from fastapi.testclient import TestClient

from volleycuts.core.config import load_settings
from volleycuts.web.app import create_app
from volleycuts.web.auth import PAGE
from volleycuts.web.capture_ui import CAPTURE_UI
from volleycuts.web.clips_ui import CLIPS_UI
from volleycuts.web.monitor import MONITOR_UI
from volleycuts.web.vision_ui import VISION_UI


class IDs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []

    def handle_starttag(self, tag, attrs):
        value = dict(attrs).get("id")
        if value:
            self.ids.append(value)


def test_shell_preserves_controls_and_serves_only_allowed_static_files(tmp_path):
    settings = replace(load_settings({}), data_dir=tmp_path / "data", log_dir=tmp_path / "logs")
    with TestClient(create_app(settings), base_url="http://127.0.0.1:8000") as client:
        page = client.get("/")
        assert page.status_code == 200
        learning = (
            Path(__file__).resolve().parents[2]
            / "src"
            / "volleycuts"
            / "web"
            / "static"
            / "learning.html"
        ).read_text(encoding="utf-8")
        expected, actual = IDs(), IDs()
        expected.feed(PAGE + MONITOR_UI + CLIPS_UI + CAPTURE_UI + VISION_UI + learning)
        actual.feed(page.text)
        assert set(expected.ids) <= set(actual.ids)
        assert len(actual.ids) == len(set(actual.ids))
        for item in (
            "dashboard",
            "monitoramento",
            "automaticos",
            "biblioteca",
            "memoria",
            "visao",
            "historico",
            "configuracoes",
        ):
            assert f'id="page-{item}"' in page.text
        for asset in (
            "ui.css",
            "ui.js",
            "volleycuts-icon.png",
            "clips.css",
            "clips.js",
            "automation.css",
            "automation.js",
            "learning.css",
            "learning.js",
        ):
            response = client.get("/static/" + asset)
            assert response.status_code == 200
            assert response.headers["x-content-type-options"] == "nosniff"
            assert response.headers["cache-control"] == "no-store"
            assert (
                client.get("/static/" + asset, headers={"host": "evil.example"}).status_code == 403
            )
        assert client.get("/static/unknown").status_code == 404
        assert (
            client.post(
                "/api/v1/score-automation/matches",
                json={"identifier": "f" * 32},
                headers={"Origin": "https://evil.example"},
            ).status_code
            == 403
        )
        assert client.get("/api/v1/score-automation/matches").json() == {"matches": []}
        assert "img-src 'self' data:" in page.headers["content-security-policy"]
        assert "https:" not in page.headers["content-security-policy"]
