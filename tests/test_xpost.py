import json
from datetime import date

import pytest
from PIL import Image

from outliers.card import render_card
from outliers.config import load_config
from outliers.xpost import MAX_ALT, MAX_POST, alt_text, caption, post_report, skip_reason, x_length

D = date(2026, 11, 30)


def item(i, kind="personal", name="Isaiah Joe"):
    return {"kind": kind, "name": name, "team": "DET", "rank": i,
            "line": "18 pts, 8 reb, 10 ast, 3 stl · 6-13 FG, 4-10 3PT · 31 min",
            "reason": "10 AST vs 1.8 expected (a 1-in-2,700 game for this player; highest in 3 seasons)",
            "brief": "10 AST vs 1.8 expected (1-in-2,700)", "context": ["6 STL vs 1.2 expected (1-in-700)"]}


def report(n=4, **kw):
    return {"date": D.isoformat(), "games": 7, "quiet_night": False, "warnings": [],
            "items": [item(i + 1) for i in range(n)], **kw}


@pytest.fixture
def xcfg():
    return {**load_config()["x"], "handle": "@TestBot"}


@pytest.mark.parametrize("n", [0, 1, 10])
def test_card_renders(tmp_path, n):
    r = report(n)
    r["items"] = [item(i, kind, "Giannis Antetokounmpo " * (i % 3 + 1))
                  for i, kind in zip(range(n), ["personal", "league", "team", "under"] * 3)]
    out = render_card(r, tmp_path / "c.png", "@TestBot")
    w, h = Image.open(out).size
    assert w == 1200 and 300 < h <= 2400


def test_caption_and_alt_fit(xcfg):
    r = report(10)
    r["items"][0]["name"] = "Very " * 40 + "Long Name"
    text = caption(r, xcfg["caption"])
    assert x_length(text) <= MAX_POST and "+9 more" in text
    assert "a 1-in-2,700 game" in caption(report(1), xcfg["caption"])
    assert "more" not in caption(report(1), xcfg["caption"])
    assert len(alt_text(report(10))) <= MAX_ALT
    quiet = caption(report(3, quiet_night=True), xcfg["caption"], xcfg["caption_quiet"])
    assert quiet.startswith("🏀 Quiet night") and "+2 more" in quiet and x_length(quiet) <= MAX_POST


def test_x_length_counts_emoji_double():
    assert x_length("abc") == 3 and x_length("🏀") == 2 and x_length("Jokić") == 5


def test_skip_reasons(tmp_path, xcfg):
    posted = tmp_path / "p.json"
    assert skip_reason(report(), xcfg, posted, False) is None
    assert "warnings" in skip_reason(report(warnings=["1 game missing"]), xcfg, posted, False)
    assert skip_reason(report(quiet_night=True), xcfg, posted, False) is None
    quiet_off = {**xcfg, "post_quiet_nights": False}
    assert skip_reason(report(quiet_night=True), quiet_off, posted, False) == "quiet night"
    assert skip_reason(report(0), xcfg, posted, False) == "no items"
    posted.write_text("{}")
    assert "already posted" in skip_reason(report(), xcfg, posted, False)
    assert skip_reason(report(), xcfg, posted, True) is None


class FakeClient:
    def __init__(self):
        self.calls = []

    def upload_image(self, path):
        self.calls.append(("upload", path.name))
        return "m1"

    def set_alt_text(self, media_id, text):
        self.calls.append(("alt", media_id))

    def create_post(self, text, media_ids):
        self.calls.append(("post", media_ids))
        return "123"


def test_post_report_records_and_never_double_posts(tmp_path, xcfg):
    (tmp_path / f"{D}.json").write_text(json.dumps(report()))
    client = FakeClient()
    res = post_report(tmp_path, D, xcfg, client=client)
    assert res.posted and client.calls == [("upload", f"{D}.png"), ("alt", "m1"), ("post", ["m1"])]
    rec = json.loads((tmp_path / f"{D}.posted.json").read_text())
    assert rec["post_id"] == "123" and rec["url"] == "https://x.com/TestBot/status/123"

    again = post_report(tmp_path, D, xcfg, client=client)
    assert not again.posted and "already posted" in again.reason and len(client.calls) == 3


def test_dry_run_never_calls_x(tmp_path, xcfg, capsys):
    (tmp_path / f"{D}.json").write_text(json.dumps(report()))
    client = FakeClient()
    post_report(tmp_path, D, xcfg, dry_run=True, client=client)
    assert client.calls == [] and "caption" in capsys.readouterr().out
    assert not (tmp_path / f"{D}.posted.json").exists()
