"""Render a night's report (the JSON written by report.py) as a PNG card for posting."""

from datetime import date
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

WIDTH = 1200
PAD = 56
RANK_W = 64
MAX_HEIGHT = 2400

BG = "#FAFAF7"
INK = "#14161A"
MUTED = "#6B7079"
RULE = "#E4E2DC"
ACCENT = "#E8590C"
BADGES = {  # kind -> (label, colour)
    "personal": ("PERSONAL", "#2563EB"),
    "league": ("LEAGUE-WIDE", "#7C3AED"),
    "team": ("TEAM", "#0D9488"),
    "under": ("OFF NIGHT", "#DC2626"),
}

FONT_FILE = "/System/Library/Fonts/Avenir Next.ttc"
FACES = {"regular": 7, "medium": 5, "demi": 2, "bold": 0, "heavy": 8}


def _font(face: str, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(FONT_FILE, size, index=FACES[face])
    except OSError:  # not on macOS: fall back to Pillow's bundled font
        return ImageFont.load_default(size)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, width: int, max_lines: int) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if draw.textlength(trial, font=font) <= width:
            cur = trial
            continue
        if cur:
            lines.append(cur)
        cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        while lines[-1] and draw.textlength(lines[-1] + "…", font=font) > width:
            lines[-1] = lines[-1].rsplit(" ", 1)[0] if " " in lines[-1] else lines[-1][:-1]
        lines[-1] = lines[-1].rstrip(";,") + "…"
    return lines


def who(item: dict) -> tuple[str, str]:
    return (item["name"], "") if item["kind"] == "team" else (item["name"], item["team"])


def why(item: dict) -> str:
    return "; ".join([item["reason"]] + [f"also {x}" for x in item.get("context", [])])


def render_card(report: dict, out: Path, handle: str = "", max_items: int = 10) -> Path:
    d = date.fromisoformat(report["date"])
    items = report["items"][:max_items]
    f = {
        "kicker": _font("bold", 22), "title": _font("heavy", 56), "sub": _font("medium", 24),
        "rank": _font("heavy", 40), "name": _font("bold", 32), "team": _font("demi", 24),
        "badge": _font("bold", 17), "line": _font("medium", 22), "why": _font("medium", 25),
        "foot": _font("medium", 20),
    }
    # Lay out on a tall scratch canvas, then crop to the content.
    img = Image.new("RGB", (WIDTH, MAX_HEIGHT), BG)
    draw = ImageDraw.Draw(img)
    text_x = PAD + RANK_W
    text_w = WIDTH - text_x - PAD

    y = PAD
    draw.text((PAD, y), "NBA OUTLIERS", font=f["kicker"], fill=ACCENT)
    y += 36
    draw.text((PAD, y), f"{d.strftime('%A, %b')} {d.day}", font=f["title"], fill=INK)
    y += 72
    n = report["games"]
    sub = (f"{n} game{'s' if n != 1 else ''} · "
           + ("quiet night: nothing cleared the bar, so here are the closest calls"
              if report["quiet_night"] else "the rarest performances of the night"))
    draw.text((PAD, y), sub, font=f["sub"], fill=MUTED)
    y += 56
    draw.rectangle((PAD, y, WIDTH - PAD, y + 3), fill=INK)
    y += 30

    for i, item in enumerate(items):
        if y > MAX_HEIGHT - 300:
            break
        top = y
        draw.text((PAD, y - 4), str(item.get("rank", i + 1)), font=f["rank"], fill=ACCENT)

        label, colour = BADGES[item["kind"]]
        bw = draw.textlength(label, font=f["badge"]) + 24
        bx = WIDTH - PAD - bw
        draw.rounded_rectangle((bx, y + 4, bx + bw, y + 34), radius=15, fill=colour)
        draw.text((bx + 12, y + 9), label, font=f["badge"], fill="white")

        name, team = who(item)
        name_room = bx - text_x - 20
        team_w = draw.textlength(f"  {team}", font=f["team"]) if team else 0
        name = _wrap(draw, name, f["name"], name_room - team_w, 1)[0]
        draw.text((text_x, y), name, font=f["name"], fill=INK)
        if team:
            draw.text((text_x + draw.textlength(name, font=f["name"]) + 12, y + 7), team,
                      font=f["team"], fill=MUTED)
        y += 46
        for ln in _wrap(draw, item["line"], f["line"], text_w, 2):
            draw.text((text_x, y), ln, font=f["line"], fill=MUTED)
            y += 30
        y += 6
        for ln in _wrap(draw, why(item), f["why"], text_w, 3):
            draw.text((text_x, y), ln, font=f["why"], fill=INK)
            y += 34
        y += 18
        if i < len(items) - 1:
            draw.line((text_x, y, WIDTH - PAD, y), fill=RULE, width=2)
            y += 24
        assert y > top

    y += 16
    draw.rectangle((PAD, y, WIDTH - PAD, y + 3), fill=INK)
    y += 22
    draw.text((PAD, y), "1-in-N = how rare the game is for that player or team, from their last 3 seasons",
              font=f["foot"], fill=MUTED)
    if handle:
        hw = draw.textlength(handle, font=f["foot"])
        draw.text((WIDTH - PAD - hw, y), handle, font=f["foot"], fill=INK)
    y += 28 + PAD

    out.parent.mkdir(parents=True, exist_ok=True)
    img.crop((0, 0, WIDTH, y)).save(out, optimize=True)
    return out
