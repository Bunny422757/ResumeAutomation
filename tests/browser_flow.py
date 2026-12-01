"""Exercise deployed HTTP, worker, Word rendering and OCR from a real browser.

Run python -m tests.browser_flow [--live]. Only the default gateway is a local fixture.
"""

import argparse
import os
import re
import socket
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager, nullcontext
from http.server import ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from zipfile import ZipFile

import pypdfium2 as pdfium
import requests
from docx import Document
from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import expect, sync_playwright

from resume_automation.studio.conversion import render_preview

from .gateway import NAMES, SUMMARY, Gateway, facts


def fixtures(root):
    paths = []
    for i, name in enumerate(NAMES):
        folder = root / str(i)
        folder.mkdir()
        lines = [name, "Professional Summary", SUMMARY, "Technical Skills", "Languages: Python, SQL"]
        for project in facts(name)["projects"]:
            lines.extend(
                [
                    "Project: " + project["project_title"],
                    "Client: Example Services",
                    "Role: " + project["role"],
                    "Responsibilities:",
                    "- " + project["responsibilities"][0],
                ]
            )
        path = folder / "resume.docx"
        document = Document()
        for line in lines:
            document.add_paragraph(line)
        document.save(path)
        if i == 1:
            path = render_preview(path, folder)
        if i in (2, 3):
            image = Image.new("RGB", (1100, 470), "white")
            draw = ImageDraw.Draw(image)
            font_path = (
                Path(__file__).resolve().parents[1] / "src/resume_automation/studio/static/dm-sans.ttf"
            )
            font = ImageFont.truetype(str(font_path), size=35)
            for line_number, line in enumerate(lines):
                draw.text((32, 28 + 78 * line_number), line, font=font, fill="black")
            path = path.with_suffix(".png" if i == 2 else ".pdf")
            image.save(path)
        paths.append(path)
    return paths


@contextmanager
def server(folder, live):
    with ExitStack() as cleanup:
        env = {**os.environ, "STUDIO_DATA_DIR": str(folder / "data"), "STUDIO_SECURE_COOKIE": "false"}
        if not live:
            gateway = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
            cleanup.callback(gateway.server_close)
            Thread(target=gateway.serve_forever, daemon=True).start()
            cleanup.callback(gateway.shutdown)
            env.update(API_KEY="fixture", API_URL=f"http://127.0.0.1:{gateway.server_port}/extract")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        proc = subprocess.Popen(
            [sys.executable, "-m", "resume_automation.studio", "--host", "127.0.0.1", "--port", str(port)],
            env=env,
        )
        try:
            url = f"http://127.0.0.1:{port}"
            for _ in range(120):
                if proc.poll() is not None:
                    raise RuntimeError("Studio process exited during startup.")
                try:
                    if requests.get(url + "/health", timeout=1).ok:
                        break
                except requests.ConnectionError:
                    pass
                time.sleep(0.5)
            else:
                raise TimeoutError("Studio did not start.")
            yield url
        finally:
            proc.terminate()
            proc.wait(timeout=10)


def verify_files(page, total=5, successful=range(5)):
    rows = page.locator("#outputs li")
    expect(rows).to_have_count(total)
    for i in successful:
        name = NAMES[i]
        item = rows.nth(i)
        item.get_by_role("button", name="Preview").click()
        frame = page.locator("#frame")
        expect(frame).to_be_visible()
        expect(frame).to_have_js_property("complete", True)
        assert frame.evaluate("img => img.naturalWidth") > 0
        response = page.request.get(page.locator("#open-preview").get_attribute("href"))
        assert response.ok and response.headers["content-type"].startswith("application/pdf")
        with pdfium.PdfDocument(response.body()) as pdf:
            text = pdf[0].get_textpage().get_text_bounded()
            assert name in text, (i + 1, name, text[:75])
            if len(pdf) > 1:
                page.get_by_role("button", name="Next page").click()
                expect(page.locator("#page-number")).to_contain_text("Page 2")
                page.get_by_role("button", name="Previous page").click()
                expect(page.locator("#page-number")).to_contain_text("Page 1")
        page.get_by_role("button", name="Close preview").click()
        with page.expect_download() as event:
            item.get_by_role("link", name="Download").click()
        doc = Document(event.value.path())
        assert doc.tables[0].cell(0, 0).text.strip() == name
        assert SUMMARY in doc.tables[0].cell(1, 0).text
        if i == 4:
            assert len(doc.tables) == 6
    with page.expect_download() as event:
        page.get_by_role("link", name="Download all").click()
    with ZipFile(event.value.path()) as archive:
        assert len(set(archive.namelist())) == len(successful)
        for i, filename in zip(successful, archive.namelist()):
            doc = Document(BytesIO(archive.read(filename)))
            assert doc.tables[0].cell(0, 0).text.strip() == NAMES[i]


def run(live=False, screenshots=None, base_url=None):
    with TemporaryDirectory() as tmp, sync_playwright() as playwright:
        folder = Path(tmp)
        paths = fixtures(folder)
        with (nullcontext(base_url) if base_url else server(folder, live)) as url:
            browser = playwright.chromium.launch()
            context = browser.new_context(base_url=url, viewport={"width": 1440, "height": 980})
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto("/")
            expect(page.get_by_role("button", name="Choose files")).to_be_enabled()
            if screenshots:
                screenshots.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=screenshots / "desktop.png", full_page=True)
            page.get_by_role("button", name="Quick guide").click()
            page.get_by_role("button", name="Close guide").click()
            page.get_by_role("button", name="Preview the template").click()
            expect(page.locator("#frame")).to_be_visible()
            page.keyboard.press("Escape")
            page.locator("#picker").set_input_files(paths[:4])
            expect(page.get_by_role("button", name="Convert batch")).to_be_enabled()
            page.locator("#picker").set_input_files(paths[3:])
            expect(page.get_by_role("alert")).to_contain_text("five")
            page.locator("#picker").set_input_files(paths[-1])
            page.get_by_role("button", name="Convert batch").click()
            expect(page.locator("#stage-title")).to_have_text("Processing resumes")
            page.reload()
            expect(page.locator("#stage-title")).to_have_text(
                re.compile("^(Your resumes are ready|Some resumes are ready|No resumes were converted|Batch unavailable)$"),
                timeout=1_200_000,
            )
            assert page.locator("#stage-title").inner_text() == "Your resumes are ready", page.locator(
                "#message"
            ).inner_text()
            verify_files(page)
            page.set_viewport_size({"width": 390, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            if screenshots:
                page.screenshot(path=screenshots / "mobile-results.png", full_page=True)
            page.get_by_role("button", name="New batch").click()
            if not live:
                page.locator("#picker").set_input_files(paths[0])
                page.get_by_role("button", name="Convert batch").click()
                expect(page.locator("#stage-title")).to_have_text("Your resumes are ready", timeout=150_000)
                expect(page.locator("#count")).to_have_text("1 / 1")
                verify_files(page, 1, [0])
                page.get_by_role("button", name="New batch").click()
                paths[1].write_bytes(b"%PDF-corrupt")
                paths[3].write_bytes(b"damaged")
                page.locator("#picker").set_input_files(paths)
                page.get_by_role("button", name="Convert batch").click()
                expect(page.locator("#stage-title")).to_have_text("Some resumes are ready", timeout=240_000)
                page.reload()
                expect(page.locator("#count")).to_have_text("3 / 5")
                for index in (1, 3):
                    failed = page.locator("#outputs li").nth(index)
                    expect(failed).to_contain_text("Failed")
                    expect(failed.get_by_role("link")).to_have_count(0)
                verify_files(page, 5, [0, 2, 4])
                page.get_by_role("button", name="New batch").click()
                page.locator("#picker").set_input_files(paths[3])
                page.get_by_role("button", name="Convert batch").click()
                expect(page.locator("#stage-title")).to_have_text("No resumes were converted")
                expect(page.get_by_role("link", name="Download all")).not_to_be_visible()
                page.get_by_role("button", name="New batch").click()
                expect(page.get_by_role("button", name="Choose files")).to_be_enabled()
            assert not errors, errors
            browser.close()
    print("Passed browser upload, refresh, results, PDF previews, Word downloads and ZIP checks.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--url", help="Exercise an already running test deployment")
    args = parser.parse_args()
    run(args.live, args.screenshots, args.url)
