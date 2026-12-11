"""Phase 5 tests: server-rendered HTML pages, accessibility attributes, and XSS escaping."""

import re
from datetime import UTC, datetime, timedelta, timezone
from html.parser import HTMLParser
from io import BytesIO

from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings
from app.main import create_app
from app.services.gemini_client import GeminiService


class AccessibilityHTMLChecker(HTMLParser):
    """Lightweight HTML parser checking labels, alt text, landmarks, and lang."""

    def __init__(self) -> None:
        super().__init__()
        self.html_lang: str | None = None
        self.has_skip_link = False
        self.has_header = False
        self.has_nav = False
        self.has_main = False
        self.has_footer = False
        self.has_h1 = False
        self.has_aria_live = False
        self.labels_for: set[str] = set()
        self.form_control_ids: list[str] = []
        self.imgs_missing_alt: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "html":
            self.html_lang = attr_map.get("lang")
        elif tag == "a" and attr_map.get("href") == "#main-content":
            self.has_skip_link = True
        elif tag == "header":
            self.has_header = True
        elif tag == "nav":
            self.has_nav = True
        elif tag == "main":
            self.has_main = True
        elif tag == "footer":
            self.has_footer = True
        elif tag == "h1":
            self.has_h1 = True
        elif tag == "label" and attr_map.get("for"):
            self.labels_for.add(str(attr_map["for"]))
        elif tag in ("input", "select", "textarea"):
            if attr_map.get("type") != "hidden":
                self.form_control_ids.append(attr_map.get("id") or "")
        elif tag == "img":
            alt = attr_map.get("alt")
            if alt is None or not alt.strip():
                self.imgs_missing_alt.append(attr_map.get("src") or "unknown")

        if "aria-live" in attr_map:
            self.has_aria_live = True


def _assert_accessible_html(html: str) -> AccessibilityHTMLChecker:
    checker = AccessibilityHTMLChecker()
    checker.feed(html)
    assert checker.html_lang == "en"
    assert checker.has_skip_link
    assert checker.has_header
    assert checker.has_nav
    assert checker.has_main
    assert checker.has_footer
    assert checker.has_h1
    assert checker.has_aria_live
    assert checker.imgs_missing_alt == []
    for ctrl_id in checker.form_control_ids:
        assert ctrl_id, "Every visible form control must have an id"
        assert ctrl_id in checker.labels_for, f"Control '{ctrl_id}' missing <label for>"
    return checker


def _client() -> TestClient:
    return TestClient(
        create_app(
            Settings(
                storage_backend="memory",
                gemini_api_key="",
                use_vertex_ai=False,
                seed_demo_data=True,
            )
        )
    )


def _sample_jpeg() -> bytes:
    img = Image.new("RGB", (120, 90), color=(90, 50, 20))
    buf = BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


def test_public_pages_and_static_assets_accessible() -> None:
    """Home, Lost/Found forms, Browse, and static CSS/JS render accessibly."""
    with _client() as client:
        for path in ("/", "/report/lost", "/report/found", "/browse"):
            resp = client.get(path)
            assert resp.status_code == 200
            _assert_accessible_html(resp.text)

        css = client.get("/static/styles.css")
        js = client.get("/static/app.js")
        assert css.status_code == 200
        assert "@media (prefers-reduced-motion: reduce)" in css.text
        assert js.status_code == 200
        total_static_bytes = len(css.content) + len(js.content)
        assert total_static_bytes < 80 * 1024

        # Theme toggle has accessible name and upload zone is keyboard-focusable
        home_html = client.get("/").text
        assert 'id="theme-toggle"' in home_html
        assert 'aria-label="Switch to light theme"' in home_html
        assert '<link rel="icon" href="/static/favicon.svg" type="image/svg+xml">' in home_html

        fav_svg = client.get("/static/favicon.svg")
        assert fav_svg.status_code == 200
        assert "image/svg+xml" in fav_svg.headers["content-type"]

        fav_ico = client.get("/favicon.ico")
        assert fav_ico.status_code == 200
        assert "image/svg+xml" in fav_ico.headers["content-type"]

        form_html = client.get("/report/found").text
        assert 'id="upload-dropzone"' in form_html
        assert 'tabindex="0"' in form_html

        # Strict CSP compliance: no inline <style>, <script>, or style= attributes
        for path in ("/", "/report/lost", "/report/found", "/browse"):
            page_html = client.get(path).text
            assert "<style" not in page_html
            assert " style=" not in page_html
            assert not re.search(r"<script(?![^>]*\bsrc=)", page_html)


def test_html_form_submission_escapes_xss_and_renders_management_flow() -> None:
    """HTML form submission escapes XSS, displays management link, notifications, and claim."""
    past = (datetime.now(UTC) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    with _client() as client:
        # Submit found item via HTML form with XSS payload in description
        resp = client.post(
            "/report/found",
            data={
                "category": "Wallet / Purse",
                "description": (
                    "Brown leather Fossil wallet <script>alert('xss')</script> at Canteen."
                ),
                "private_notes": "Red metro pass and initials A.S.",
                "event_timestamp": past,
                "location": "Canteen",
                "contact_name": "Meera",
                "contact_email": "meera@campus.edu",
            },
            files={"photo": ("wallet.jpg", _sample_jpeg(), "image/jpeg")},
        )
        assert resp.status_code == 201
        assert "<script>alert('xss')</script>" not in resp.text
        _assert_accessible_html(resp.text)

        match = re.search(r"/reports/(rep-[a-f0-9]+)\?token=([A-Za-z0-9_-]+)", resp.text)
        assert match is not None
        item_id, token = match.group(1), match.group(2)

        detail = client.get(f"/reports/{item_id}?token={token}")
        assert detail.status_code == 200
        assert "<script>alert('xss')</script>" not in detail.text
        assert "&lt;script&gt;alert(&#39;xss&#39;)&lt;/script&gt;" in detail.text
        _assert_accessible_html(detail.text)

        notif = client.get(f"/reports/{item_id}/notifications?token={token}")
        assert notif.status_code == 200
        _assert_accessible_html(notif.text)

        pickup = client.get(f"/reports/{item_id}/pickup?token={token}")
        assert pickup.status_code == 200
        _assert_accessible_html(pickup.text)


def test_ui_displays_ist_while_storing_utc_and_public_fallback_embedding() -> None:
    """UI formats timestamps in IST (Asia/Kolkata) while API/storage stay in UTC."""
    ist = timezone(timedelta(hours=5, minutes=30))
    now_ist = datetime.now(ist) - timedelta(hours=1)
    submitted_ist_str = now_ist.strftime("%Y-%m-%dT%H:%M")
    expected_ist_display = now_ist.strftime("%Y-%m-%d %H:%M IST")

    vec = GeminiService.fallback_embedding("blue steel water bottle")
    assert len(vec) == 64

    with _client() as client:
        resp = client.post(
            "/report/lost",
            data={
                "category": "Bottles",
                "description": "Blue stainless steel bottle lost near Canteen.",
                "private_notes": "Sticker inside cap",
                "event_timestamp": submitted_ist_str,
                "location": "Canteen",
                "contact_name": "Ananya",
                "contact_email": "ananya@campus.edu",
            },
        )
        assert resp.status_code == 201
        match = re.search(r"/reports/(rep-[a-f0-9]+)\?token=([A-Za-z0-9_-]+)", resp.text)
        assert match is not None
        item_id, token = match.group(1), match.group(2)

        detail_html = client.get(f"/reports/{item_id}?token={token}").text
        assert expected_ist_display in detail_html
        assert "UTC" not in detail_html

        browse_html = client.get("/browse").text
        assert "IST" in browse_html

        # Stored event_timestamp in JSON API remains UTC
        api_item = client.get(f"/api/reports/{item_id}").json()
        stored_ts = datetime.fromisoformat(api_item["event_timestamp"])
        assert stored_ts.utcoffset() == timedelta(0)
        expected_utc_dt = now_ist.replace(second=0, microsecond=0).astimezone(UTC)
        assert abs((stored_ts - expected_utc_dt).total_seconds()) < 60
