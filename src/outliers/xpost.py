"""Post a night's report to X: caption + image card + alt text.

Credentials live in the macOS Keychain (service = [x] keychain_service), stored by
`nba-outliers x-setup`. They are never read from the repo or config.toml.
"""

import json
import logging
import time
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

from .card import render_card, who

log = logging.getLogger(__name__)

API = "https://api.x.com/2"
CRED_KEYS = ("api_key", "api_secret", "access_token", "access_token_secret")
MAX_POST = 280
MAX_ALT = 1000


class XError(Exception):
    """Posting failed in a way retrying won't fix (auth, credits, bad request)."""


# ---------- text ----------

def x_length(text: str) -> int:
    """Approximate X's weighted length: most non-Latin characters and emoji count as 2."""
    n = 0
    for ch in text:
        cp = ord(ch)
        light = cp <= 0x10FF or 0x2000 <= cp <= 0x200D or 0x2010 <= cp <= 0x201F or 0x2032 <= cp <= 0x2037
        n += 1 if light or unicodedata.category(ch) == "Mn" else 2
    return n


def caption(report: dict, template: str, quiet_template: str | None = None) -> str:
    if report["quiet_night"] and quiet_template:
        template = quiet_template
    d = date.fromisoformat(report["date"])
    items = report["items"]
    first = items[0]
    name, team = who(first)
    rest = len(items) - 1
    fields = {
        "date": f"{d.strftime('%a, %b')} {d.day}",
        "games": report["games"],
        "more": f"+{rest} more 👇" if rest else "",
    }
    for brief in (first["reason"], first["brief"], first["brief"].split(" (")[0]):
        top = f"{name}{f' ({team})' if team else ''}: {brief}"
        text = template.format(top=top, **fields).strip()
        if x_length(text) <= MAX_POST:
            return text
    # Still too long (absurd name): trim the top line, keep the rest of the template.
    while x_length(text) > MAX_POST:
        top = top[:-1]
        text = template.format(top=top.rstrip() + "…", **fields).strip()
    return text


def alt_text(report: dict) -> str:
    """The full list as text; drops box-score lines, then trailing items, to fit."""
    d = date.fromisoformat(report["date"])
    head = f"NBA outliers for {d.strftime('%A, %b')} {d.day} ({report['games']} games)."
    for with_line in (True, False):
        parts = [head]
        for i, item in enumerate(report["items"], 1):
            name, team = who(item)
            line = f" {item['line']}." if with_line else ""
            nxt = f"{i}. {name}{f' ({team})' if team else ''}:{line} {item['brief']}."
            if len(" ".join(parts + [nxt])) > MAX_ALT:
                break
            parts.append(nxt)
        else:
            return " ".join(parts)
    return " ".join(parts)


# ---------- credentials ----------

def load_credentials(service: str) -> dict:
    import keyring

    creds = {k: keyring.get_password(service, k) for k in CRED_KEYS}
    missing = [k for k, v in creds.items() if not v]
    if missing:
        raise XError(f"X credentials missing from Keychain ({', '.join(missing)}); run: nba-outliers x-setup")
    return creds


def stored_handle(service: str) -> str:
    """The bot's @handle, saved by x-setup after verifying the credentials."""
    try:
        import keyring
        return keyring.get_password(service, "handle") or ""
    except Exception:
        return ""


def save_credentials(service: str, creds: dict) -> None:
    import keyring

    for k, v in creds.items():
        keyring.set_password(service, k, v)


# ---------- API ----------

class XClient:
    def __init__(self, creds: dict, retries: int = 3, timeout: float = 30):
        from requests_oauthlib import OAuth1Session

        self.s = OAuth1Session(creds["api_key"], creds["api_secret"],
                               creds["access_token"], creds["access_token_secret"])
        self.retries = retries
        self.timeout = timeout

    def _request(self, method: str, path: str, **kw) -> dict:
        for attempt in range(self.retries):
            try:
                r = self.s.request(method, f"{API}{path}", timeout=self.timeout, **kw)
            except Exception as e:  # network trouble: retry
                err = f"{type(e).__name__}: {e}"
            else:
                if r.status_code < 300:
                    return r.json() if r.content else {}
                err = f"HTTP {r.status_code}: {r.text[:300]}"
                if r.status_code not in (429,) and r.status_code < 500:
                    raise XError(f"{method} {path} failed: {err}")
            wait = 5 * 2 ** attempt
            log.warning("%s %s failed (attempt %d/%d): %s; retrying in %ds",
                        method, path, attempt + 1, self.retries, err, wait)
            time.sleep(wait)
        raise XError(f"{method} {path} failed after {self.retries} attempts: {err}")

    def me(self) -> dict:
        return self._request("GET", "/users/me")["data"]

    def upload_image(self, path: Path) -> str:
        data = self._request("POST", "/media/upload",
                             files={"media": (path.name, path.read_bytes(), "image/png")},
                             data={"media_category": "tweet_image", "media_type": "image/png"})
        body = data.get("data", data)
        media_id = body.get("id") or body.get("media_id_string")
        if not media_id:
            raise XError(f"media upload returned no id: {data}")
        return str(media_id)

    def set_alt_text(self, media_id: str, text: str) -> None:
        self._request("POST", "/media/metadata",
                      json={"id": media_id, "metadata": {"alt_text": {"text": text}}})

    def create_post(self, text: str, media_ids: list[str], reply_to: str | None = None) -> str:
        body = {"text": text}
        if media_ids:
            body["media"] = {"media_ids": media_ids}
        if reply_to:
            body["reply"] = {"in_reply_to_tweet_id": reply_to}
        return self._request("POST", "/tweets", json=body)["data"]["id"]


# ---------- the posting step ----------

@dataclass
class PostResult:
    posted: bool
    reason: str
    record: Path | None = None


def posted_path(reports_dir: Path, d: date) -> Path:
    return reports_dir / f"{d.isoformat()}.posted.json"


def skip_reason(report: dict, xcfg: dict, posted: Path, repost: bool) -> str | None:
    if not report["items"]:
        return "no items"
    if report["warnings"]:
        return "report has warnings (incomplete night); rerun with --force once the data is complete"
    if report["quiet_night"] and not xcfg["post_quiet_nights"]:
        return "quiet night"
    if posted.exists() and not repost:
        return f"already posted ({posted.name})"
    return None


def post_report(reports_dir: Path, d: date, xcfg: dict, *, dry_run: bool = False,
                repost: bool = False, client: XClient | None = None) -> PostResult:
    """Render and post one night's report. Raises XError on failure (callers decide)."""
    report = json.loads((reports_dir / f"{d.isoformat()}.json").read_text())
    posted = posted_path(reports_dir, d)
    reason = skip_reason(report, xcfg, posted, repost)
    if reason and not dry_run:
        return PostResult(False, reason)

    handle = xcfg.get("handle") or stored_handle(xcfg["keychain_service"])
    png = render_card(report, reports_dir / f"{d.isoformat()}.png", handle, xcfg["max_items_in_image"])
    text = caption(report, xcfg["caption"], xcfg.get("caption_quiet"))
    alt = alt_text(report) if xcfg["alt_text"] else ""
    if dry_run:
        print(f"--- caption ({x_length(text)}/{MAX_POST}) ---\n{text}\n--- alt text ({len(alt)}) ---\n{alt}\n"
              f"--- image ---\n{png}" + (f"\n(would skip when posting: {reason})" if reason else ""))
        return PostResult(False, "dry run")

    client = client or XClient(load_credentials(xcfg["keychain_service"]))
    media_id = client.upload_image(png)
    if alt:
        try:
            client.set_alt_text(media_id, alt)
        except XError as e:  # a post without alt text beats no post
            log.warning("Alt text failed: %s", e)
    post_id = client.create_post(text, [media_id])
    url = f"https://x.com/{handle.lstrip('@') or 'i/web'}/status/{post_id}"
    posted.write_text(json.dumps({
        "post_id": post_id, "url": url, "posted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "caption": text,
    }, indent=2) + "\n")
    log.info("Posted to X: %s", url)
    return PostResult(True, url, posted)
