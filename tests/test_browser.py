import json
import os
import re
import socket
import threading
import time

import pyotp
import pytest
import uvicorn
from conftest import PASSWORD, demo_books
from PIL import Image
from playwright.sync_api import expect, sync_playwright

from app.config import Config
from app.main import create_app
from app.storage import bootstrap

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_BROWSER_TESTS") != "1",
    reason="set RUN_BROWSER_TESTS=1 and install Playwright browsers",
)


@pytest.fixture
def server(paths):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        config = Config(
            paths
            | {
                "PUBLIC_ORIGIN": origin,
                "COOKIE_SECURE": "false",
                "WATCH_LIBRARY": "false",
                "SCAN_ON_STARTUP": "false",
            }
        )
        demo_books(config.library)
        config.data.mkdir(mode=0o700)
        bootstrap(config, "browser", PASSWORD)
        app = create_app(config)
        app.state.library.scan()
        worker = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False, proxy_headers=False))
        thread = threading.Thread(target=worker.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        deadline = time.monotonic() + 10
        try:
            while not worker.started and thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert worker.started
            yield origin, config
        finally:
            worker.should_exit = True
            thread.join(timeout=10)


def enroll_browser(page, origin, now=None):
    page.goto(origin + "/")
    page.get_by_label("아이디").fill("browser")
    page.get_by_label("비밀번호").fill(PASSWORD)
    page.get_by_role("button", name="로그인", exact=True).click()
    page.get_by_role("button", name="등록 키 표시").click()
    secret = page.locator("#auth-root code").inner_text()
    page.get_by_label("6자리 인증 코드").fill(
        pyotp.TOTP(secret).now() if now is None else pyotp.TOTP(secret).at(now)
    )
    page.get_by_role("button", name="확인", exact=True).click()
    expect(page.get_by_role("heading", name="복구 코드를 저장하세요")).to_be_visible()
    page.get_by_role("link", name="서재로 이동").click()
    expect(page.get_by_role("heading", name="내 서재")).to_be_visible()
    return secret


def open_book(page):
    page.get_by_role("link", name="달빛 도서관 14화").click()
    expect(page.get_by_role("heading", name="회차 목록")).to_be_visible()
    expect(page.locator(".book-summary")).not_to_contain_text("null")
    page.get_by_role("link", name="1", exact=True).click()
    expect(page.locator(".reader-label")).to_have_text("달빛 도서관 · 1")
    return page.url.rsplit("/", 1)[1]


def put_settings(context, origin, **overrides):
    me = context.request.get(origin + "/api/v1/me").json()
    route = origin + "/api/v1/settings"
    state = context.request.get(route).json()
    state["settings"].update(overrides)
    updated = context.request.put(
        route,
        data={
            "settings": state["settings"],
            "expected_revision": state["revision"],
        },
        headers={"origin": origin, "x-csrf-token": me["csrf"]},
    )
    assert updated.ok, updated.text()


def choose_setting(page, label, value):
    page.get_by_role("button", name=re.compile(r"^" + re.escape(label) + r" · ")).click()
    picker = page.get_by_role("dialog", name=label, exact=True)
    picker.get_by_role("option", name=value, exact=True).click()
    picker.get_by_role("button", name="선택", exact=True).click()
    expect(page.get_by_role("button", name=f"{label} · {value}", exact=True)).to_be_visible()


def dimensions(page):
    return page.locator(".spread:not(.page-measure)").evaluate("""spread => ({
      columns: Number(spread.dataset.columns),
      overflows: [...spread.querySelectorAll('.reader-page')].some(page => {
        const copy = page.querySelector('.page-copy');
        if (!copy) return false;
        const style = getComputedStyle(page);
        return copy.getBoundingClientRect().height > page.clientHeight
          - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom) + 1
          || copy.scrollWidth > copy.clientWidth + 1;
      }),
    })""")


@pytest.mark.parametrize("engine", ["chromium", "firefox", "webkit"])
def test_browser_auto_modes_and_reader(server, engine):
    origin, config = server
    config.custom.joinpath("custom.css").write_text(":root { --reader-letter-spacing: 0.6px; }")
    with sync_playwright() as playwright:
        browser = getattr(playwright, engine).launch()
        page = browser.new_page(viewport={"width": 390, "height": 844}, reduced_motion="reduce")
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        enroll_browser(page, origin)
        chapter_id = open_book(page)
        expect(page.locator(".is-scroll")).to_be_visible()
        expect(page.locator(".reader-line").filter(has_text="<img onerror")).to_have_count(1)
        assert page.locator(".scroll-strip img").count() == 0
        expect(page.locator(".reader-line.tail").first).to_be_visible()
        assert (
            page.locator(".reader-line").first.evaluate("p => getComputedStyle(p).letterSpacing") == "0.6px"
        )
        page.set_viewport_size({"width": 768, "height": 1024})
        expect(page.locator(".spread:not(.page-measure)")).to_have_attribute("data-columns", "1")
        assert dimensions(page) == {"columns": 1, "overflows": False}
        page.set_viewport_size({"width": 1024, "height": 768})
        expect(page.locator(".spread:not(.page-measure)")).to_have_attribute("data-columns", "2")
        assert dimensions(page) == {"columns": 2, "overflows": False}
        assert page.locator(".reader-page[data-chapter]").first.get_attribute("data-chapter") == chapter_id
        before = page.locator(".reader-page[data-chapter]").first.get_attribute("data-start")
        page.get_by_role("button", name="다음 페이지").click()
        expect(page.locator(".reader-page[data-chapter]").first).not_to_have_attribute("data-start", before)
        expect(page.locator(".turn-overlay")).to_have_count(0)
        page.get_by_role("button", name="설정").click()
        choose_setting(page, "글자 크기", "26 px")
        page.get_by_label("글꼴", exact=True).select_option("sans")
        page.get_by_label("대사 말풍선").select_option("false")
        page.get_by_label("기기 공통 보기").select_option("single")
        page.get_by_role("button", name="저장", exact=True).click()
        expect(page.locator(".spread:not(.page-measure)")).to_have_attribute("data-columns", "1")
        expect(page.locator(".reader-line.dialogue")).to_have_count(0)
        assert page.locator(".page-copy").first.evaluate("p => getComputedStyle(p).fontSize") == "26px"
        assert page.locator(".page-copy").first.evaluate(
            "p => getComputedStyle(p).fontFamily.includes('Reader Noto Sans KR')"
        )
        assert page.evaluate("""[...document.fonts].some(
          font => font.family.includes('Reader Noto Sans KR') && font.status === 'loaded')""")
        assert not errors
        browser.close()


def wait_for_progress(context, origin, chapter, predicate):
    deadline = time.monotonic() + 12
    latest = None
    while time.monotonic() < deadline:
        latest = context.request.get(origin + f"/api/v1/progress/{chapter}").json()
        if predicate(latest):
            return latest
        time.sleep(0.12)
    raise AssertionError(f"Reading progress did not settle: {latest}")


def test_pagination_ranges_queued_turns_and_conflict(server):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        a = browser.new_context(viewport={"width": 768, "height": 670}, has_touch=True)
        page = a.new_page()
        enroll_browser(page, origin)
        chapter = open_book(page)
        expect(page.locator(".spread:not(.page-measure)")).to_have_attribute("data-columns", "1")
        path = origin + "/read/" + chapter
        chapter_api = origin + "/api/v1/chapters/" + chapter
        source = a.request.get(chapter_api + "/content").json()
        length = source["length"]
        expected = "".join(line["text"] + ("\n" if line["newline"] else "") for line in source["lines"])
        wait_for_progress(a, origin, chapter, lambda item: item["offset_utf16"] is not None)
        put_settings(a, origin, animation=False)
        page.reload()
        exact = page.locator(".reader-page[data-chapter]")
        end = 0
        steps = 0
        while end < length:
            expect(exact).to_have_attribute("data-start", str(end))
            data = exact.evaluate("""node => ({
              end: Number(node.dataset.end),
              fragments: [...node.querySelectorAll('.reader-line')].map(p => [
                Number(p.dataset.start), Number(p.dataset.end), p.textContent
              ]),
            })""")
            assert data["end"] > end
            assert not dimensions(page)["overflows"]
            for start, fragment_end, value in data["fragments"]:
                raw = expected.encode("utf-16-le")
                assert raw[start * 2 : fragment_end * 2].decode("utf-16-le") == value
            end = data["end"]
            steps += 1
            if end < length:
                page.get_by_role("button", name="다음 페이지").click()
        assert steps > 4
        expect(exact).to_have_attribute("data-chapter", chapter)
        page.get_by_role("button", name="다음 페이지").click()
        expect(page.locator(".reader-label")).to_have_text("달빛 도서관 · 2")

        put_settings(a, origin, animation=True, duration=100)
        second_context = browser.new_context(
            storage_state=a.storage_state(), viewport={"width": 768, "height": 670}, has_touch=True
        )
        other = second_context.new_page()
        shared = page.url
        second_chapter = shared.rsplit("/", 1)[1]
        wait_for_progress(a, origin, second_chapter, lambda item: item["resume_chapter_id"] == second_chapter)
        assert a.request.get(origin + f"/api/v1/progress/{chapter}").json()["completed_at"]
        page.reload()
        expect(page.locator(".reader-label")).to_have_text("달빛 도서관 · 2")
        other.goto(shared)
        expect(other.locator(".reader-label")).to_have_text("달빛 도서관 · 2")
        baseline = page.locator(".reader-page[data-chapter]").get_attribute("aria-label")
        page.locator(".reader-stage").evaluate("""stage => {
          for (let i = 0; i < 10; i++) {
            const opts = {bubbles: true, isPrimary: true, pointerType: 'touch', pointerId: i + 1, clientY: 400};
            stage.dispatchEvent(new PointerEvent('pointerdown', {...opts, clientX: 620}));
            stage.dispatchEvent(new PointerEvent('pointerup', {...opts, clientX: 125}));
          }
        }""")
        start_index = int(baseline.split(" · ")[-1].replace("페이지", ""))
        target_index = start_index + 10
        expect(page.locator(".page-host > .spread .reader-page[data-chapter]")).to_have_attribute(
            "aria-label", "2 · " + str(target_index) + "페이지", timeout=12_000
        )
        expect(page.locator(".turn-overlay")).to_have_count(0)
        committed = page.locator(".page-host > .spread .reader-page[data-chapter]").get_attribute(
            "data-start"
        )
        wait_for_progress(a, origin, second_chapter, lambda item: item["offset_utf16"] == int(committed))
        with other.expect_response(
            lambda response: (
                response.status == 409
                and response.request.method == "PUT"
                and response.url.endswith("/progress/" + second_chapter)
            ),
            timeout=12_000,
        ):
            other.get_by_role("button", name="다음 페이지").click()
        other_page = other.locator(".page-host > .spread .reader-page[data-chapter]")
        expect(other_page).not_to_have_attribute("data-start", committed)
        assert a.request.get(origin + f"/api/v1/progress/{second_chapter}").json()["offset_utf16"] == int(
            committed
        )
        expect(other.locator(".reader-toast")).to_be_hidden()
        expect(other.locator(".progress-status")).to_have_count(0)
        other.locator(".remote-prompt").get_by_role("button", name="이동").click()
        expect(other_page).to_have_attribute("data-start", committed)
        page.goto(path)
        expect(page.get_by_role("button", name="읽음 상태 변경")).to_have_attribute("aria-pressed", "true")
        browser.close()


@pytest.mark.parametrize("columns", [1, 2])
def test_page_break_drops_leading_blank_lines_but_preserves_text_offsets(server, columns):
    origin, config = server
    config.custom.joinpath("custom.css").write_text(
        ":root { --reader-top: 44px; --reader-bottom: 44px; "
        "--page-vertical-padding: 0px; --reader-line-height: 32px; }",
        encoding="utf-8",
    )
    first = ["첫 페이지 첫 문장", "", *[f"첫 페이지 문장 {i}" for i in range(8)]]
    second = ["두 번째 페이지 첫 문장", "", *[f"두 번째 페이지 문장 {i}" for i in range(8)]]
    third = ["세 번째 페이지 첫 문장", "마지막 문장"]
    separator = ["", " \t "]
    content = "\n".join(first + separator + second + separator + third) + "\n" * 15
    (config.library / "달빛 도서관" / "1.txt").write_text(content, encoding="utf-8")

    with sync_playwright() as playwright:
        browser = playwright.webkit.launch()
        page = browser.new_page(viewport={"width": 1180, "height": 408}, reduced_motion="reduce")
        enroll_browser(page, origin)
        put_settings(page.context, origin, mode="single" if columns == 1 else "double")
        chapter = open_book(page)
        spread = page.locator(".page-host > .spread")
        expect(spread).to_have_attribute("data-columns", str(columns))
        leaves = spread.locator(f'.reader-page[data-chapter="{chapter}"]')
        earlier = 0
        for index, expected in enumerate((first, second, third)):
            leaf = leaves.nth(index % columns)
            expect(leaf).to_have_attribute("aria-label", f"1 · {index + 1}페이지")
            expect(leaf.locator(".reader-line")).to_have_text(expected)
            expect(leaf).to_have_attribute("data-start", str(earlier))
            earlier = int(leaf.get_attribute("data-end"))
            if index in (0, 1) and (index + 1) % columns == 0:
                page.get_by_role("button", name="다음 페이지", exact=True).click()
        assert earlier == len(content)
        expect(leaves).to_have_count(1)
        expect(leaves.get_by_role("button", name="다음 화", exact=True)).to_be_visible()
        page.get_by_role("button", name="이전 페이지", exact=True).click()
        previous = leaves.nth(1 if columns == 2 else 0)
        expect(previous.locator(".reader-line").first).to_have_text(second[0])
        browser.close()


def test_splash_only_during_slow_start(server):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = playwright.webkit.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True)
        enroll_browser(page, origin)
        pending = []
        page.route("**/api/v1/me", pending.append)
        with page.expect_request("**/api/v1/me"):
            page.reload(wait_until="domcontentloaded")
        splash = page.locator("#app > .app-splash")
        expect(splash).to_have_text("")
        expect(splash).to_have_css("animation-delay", "0.3s")
        expect(splash).to_have_css("opacity", "1")
        expect(splash).to_have_css("background-image", re.compile("yeobaek-192.png"))
        pending.pop().continue_()
        expect(page.get_by_role("heading", name="내 서재")).to_be_visible()
        expect(splash).to_have_count(0)
        browser.close()


def test_navigation_keeps_content_visible_and_reuses_cached_views(server):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = playwright.webkit.launch()
        page = browser.new_page(viewport={"width": 1180, "height": 820}, reduced_motion="reduce")
        enroll_browser(page, origin)
        work = page.get_by_role("link", name="달빛 도서관 14화", exact=True)
        book_path = work.get_attribute("href")
        book_api = origin + "/api/v1" + book_path
        book_requests = []
        page.route(book_api, lambda request: book_requests.append(request))
        chapter_requests = []
        page.on("request", lambda req: chapter_requests.append(req.url) if "/chapters/" in req.url else None)
        page.evaluate("window.readerNavigationMarker = true")
        with page.expect_request(book_api):
            work.click()
            expect(page.get_by_role("heading", name="내 서재")).to_be_visible()
        assert len(book_requests) == 1
        book_requests.pop().continue_()
        expect(page.get_by_role("heading", name="회차 목록")).to_be_visible()

        chapter = page.get_by_role("link", name="1", exact=True)
        chapter_id = chapter.get_attribute("href").rsplit("/", 1)[1]
        content_api = re.compile(r"/api/v1/chapters/" + chapter_id + r"/content\?")
        requests = []
        page.route(content_api, lambda request: requests.append(request))
        with page.expect_request(content_api):
            chapter.click()
            expect(page.get_by_role("heading", name="회차 목록")).to_be_visible()
        expect(page.locator("#app > .reader")).to_have_count(0)
        assert len(requests) == 1
        assert chapter_requests == [requests[0].request.url]
        assert "include_chapter=true" in chapter_requests[0]
        requests.pop().continue_()
        expect(page.locator("#app .reader-label")).to_have_text("달빛 도서관 · 1")
        expect(page.locator("#app .reader-bar")).to_have_css("height", "40px")
        expect(page.locator("#app .reader-controls")).to_have_css("height", "40px")
        expect(page.get_by_role("button", name="설정", exact=True)).to_have_css("height", "32px")

        with page.expect_request(book_api):
            page.get_by_role("link", name="회차 목록", exact=True).click()
            expect(page.locator("#app .reader-label")).to_have_text("달빛 도서관 · 1")
        expect(chapter).to_have_count(0)
        assert page.evaluate("window.readerNavigationMarker")
        assert len(book_requests) == 1
        pending = book_requests.pop()
        response = pending.fetch()
        updated = response.json() | {"description": "백그라운드에서 갱신한 소개"}
        pending.fulfill(response=response, json=updated)
        expect(page.locator(".book-description")).to_have_text("백그라운드에서 갱신한 소개")
        chapter.click()
        expect(page.locator("#app .reader-label")).to_have_text("달빛 도서관 · 1")
        assert not requests
        assert len(chapter_requests) == 1
        browser.close()


def swipe_with_touch(locator, dx, dy):
    locator.evaluate(
        """(node, [dx, dy]) => {
      const bounds = node.getBoundingClientRect();
      const x = bounds.left + bounds.width / 2, y = bounds.top + Math.min(24, bounds.height / 2);
      const send = (type, mx, my) => {
        const touch = { identifier: 1, target: node, clientX: x + mx, clientY: y + my };
        const event = new Event(type, { bubbles: true, cancelable: true });
        Object.defineProperties(event, {
          touches: { value: type === 'touchend' ? [] : [touch] },
          changedTouches: { value: [touch] },
        });
        node.dispatchEvent(event);
      };
      send('touchstart', 0, 0);
      send('touchmove', dx / 2, dy / 2);
      send('touchend', dx, dy);
    }""",
        [dx, dy],
    )


@pytest.mark.parametrize("engine", ["webkit", "chromium"])
def test_phone_scroll_stops_at_chapter_end(server, engine):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = getattr(playwright, engine).launch()
        page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        enroll_browser(page, origin)
        open_book(page)
        expect(page.locator(".scroll-chapter")).to_have_count(1)
        reader = page.locator(".reader")
        page.evaluate("scrollTo(0, 460)")
        expect(reader).to_have_attribute("data-tools", "hidden")
        expect(page.locator(".reader-bar")).to_have_css("opacity", "0")
        expect(page.locator(".reader-controls")).to_have_css("opacity", "0")
        page.evaluate("scrollTo(0, 360)")
        expect(reader).to_have_attribute("data-tools", "visible")
        page.evaluate("scrollTo(0, 490)")
        expect(reader).to_have_attribute("data-tools", "hidden")
        page.touchscreen.tap(320, 265)
        expect(reader).to_have_attribute("data-tools", "hidden")
        page.touchscreen.tap(320, 265)
        expect(reader).to_have_attribute("data-tools", "visible")
        expect(page.locator(".scroll-chapter h2")).to_have_text("1")
        swipe = page.get_by_role("button", name="밀거나 눌러 다음 화")
        swipe.scroll_into_view_if_needed()
        expect(swipe).to_be_visible()
        expect(reader).to_have_attribute("data-tools", "hidden")
        reader.evaluate("""node => {
          window.flashes = 0;
          new MutationObserver(records => {
            if (records.some(r => r.oldValue === 'visible') || node.dataset.tools === 'visible') flashes++;
          }).observe(node, {attributes: true, attributeOldValue: true, attributeFilter: ['data-tools']});
        }""")
        expect(page.locator(".reader-label")).to_have_text("달빛 도서관 · 1")
        swipe_with_touch(swipe, 1, 15)
        expect(page.locator(".reader-label")).to_have_text("달빛 도서관 · 1")
        end_label = page.locator(".scroll-end p")
        if engine == "chromium":
            touch = page.context.new_cdp_session(page)
            box = end_label.bounding_box()
            assert box is not None
            x, y = round(box["x"] + 48), round(box["y"] + 5)
            touch.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x, "y": y}]})
            for dy in (5, 14, 24, 34, 46, 52, 64):
                touch.send(
                    "Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x, "y": y + dy}]}
                )
            touch.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        else:
            swipe_with_touch(end_label, 2, 56)
        expect(page.locator(".reader-label")).to_have_text("달빛 도서관 · 2")
        expect(page.locator(".scroll-chapter")).to_have_count(1)
        swipe.scroll_into_view_if_needed()
        swipe.click()
        expect(page.locator(".reader-label")).to_have_text("달빛 도서관 · 3")
        expect(page.locator(".scroll-chapter")).to_have_count(1)
        expect(reader).to_have_attribute("data-tools", "hidden")
        assert page.evaluate("window.flashes") == 0
        swipe_with_touch(page.locator(".scroll-chapter h2"), 0, 65)
        expect(reader).to_have_attribute("data-tools", "visible")
        browser.close()


@pytest.mark.parametrize(("engine", "width", "columns"), [("chromium", 820, 1), ("webkit", 1180, 2)])
def test_wide_page_view_turns_with_side_taps(server, engine, width, columns):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = getattr(playwright, engine).launch()
        page = browser.new_page(
            viewport={"width": width, "height": 820}, has_touch=True, reduced_motion="reduce"
        )
        enroll_browser(page, origin)
        open_book(page)
        spread = page.locator(".page-host > .spread")
        expect(spread).to_have_attribute("data-columns", str(columns))
        first = spread.locator(".reader-page[data-chapter]").first
        expect(first).to_have_attribute("aria-label", "1 · 1페이지")

        page.touchscreen.tap(width * 3 // 4, 300)
        expect(first).to_have_attribute("aria-label", f"1 · {columns + 1}페이지")
        page.touchscreen.tap(width // 4, 300)
        expect(first).to_have_attribute("aria-label", "1 · 1페이지")

        page.mouse.click(width * 3 // 4, 300)
        expect(first).to_have_attribute("aria-label", f"1 · {columns + 1}페이지")
        page.touchscreen.tap(width // 2, 300)
        expect(page.locator(".reader")).to_have_attribute("data-tools", "hidden")
        expect(first).to_have_attribute("aria-label", f"1 · {columns + 1}페이지")
        page.touchscreen.tap(width // 4, 300)
        expect(first).to_have_attribute("aria-label", "1 · 1페이지")
        page.touchscreen.tap(width * 3 // 4, 300)
        expect(first).to_have_attribute("aria-label", f"1 · {columns + 1}페이지")
        page.mouse.dblclick(width * 3 // 4, 300)
        expect(page.locator(".reader")).to_have_attribute("data-tools", "visible")
        swipe_with_touch(spread, 0, -60)
        expect(page.locator(".reader")).to_have_attribute("data-tools", "hidden")
        swipe_with_touch(spread, 0, 60)
        expect(page.locator(".reader")).to_have_attribute("data-tools", "visible")
        expect(first).to_have_attribute("aria-label", f"1 · {columns + 1}페이지")
        browser.close()


def test_ipad_touch_renders_page_turn_overlay(server):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = playwright.webkit.launch()
        page = browser.new_page(
            viewport={"width": 1180, "height": 820},
            is_mobile=True,
            has_touch=True,
            reduced_motion="no-preference",
        )
        enroll_browser(page, origin)
        open_book(page)
        spread = page.locator(".page-host > .spread")
        expect(spread).to_have_attribute("data-columns", "2")
        assert page.evaluate("""[...document.fonts].some(
          font => font.family.includes('Reader Noto Serif KR') && font.status === 'loaded')""")
        page.evaluate("document.documentElement.style.setProperty('--page-turn-duration', '500ms')")
        before = spread.locator(".reader-page[data-chapter]").first.get_attribute("data-start")
        swipe_with_touch(spread, -105, 3)
        expect(page.locator(".turn-overlay")).to_have_attribute("data-effect", "flip")
        page.set_viewport_size({"width": 820, "height": 1180})
        expect(page.locator(".turn-overlay")).to_have_count(0)
        expect(spread).to_have_attribute("data-columns", "1")
        expect(spread.locator(".reader-page[data-chapter]").first).not_to_have_attribute("data-start", before)
        page.get_by_role("button", name="다음 회차").click()
        expect(page.locator(".turn-overlay")).to_have_attribute("data-effect", "flip")
        expect(page.locator(".reader-label")).to_have_text("달빛 도서관 · 2")
        browser.close()


def test_double_stops_at_chapter_and_restores_anchor_after_css_change(server):
    origin, config = server
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(viewport={"width": 1100, "height": 800}, reduced_motion="reduce")
        page = context.new_page()
        enroll_browser(page, origin)
        chapter = open_book(page)
        me = context.request.get(origin + "/api/v1/me").json()
        meta = context.request.get(origin + "/api/v1/chapters/" + chapter).json()
        position_url = origin + "/api/v1/progress/" + chapter
        saved = context.request.get(position_url).json()
        offset = meta["length"] - 2
        stored = context.request.put(
            position_url,
            headers={"origin": origin, "x-csrf-token": me["csrf"]},
            data={
                "content_version": meta["content_version"],
                "offset_utf16": offset,
                "expected_chapter_revision": saved["chapter_revision"],
                "expected_novel_revision": saved["novel_revision"],
            },
        )
        assert stored.ok
        page.reload()
        spread = page.locator(".page-host > .spread")
        expect(spread).to_have_attribute("data-columns", "2")
        pages = spread.locator(".reader-page[data-chapter]")
        expect(pages.nth(0)).to_have_attribute("data-chapter", chapter)
        expect(pages).to_have_count(1)
        assert int(pages.nth(0).get_attribute("data-start")) <= offset
        assert int(pages.nth(0).get_attribute("data-end")) == meta["length"]
        expect(spread.locator(".reader-page").nth(1)).to_have_attribute("aria-hidden", "true")
        config.custom.joinpath("custom.css").write_text(":root { --reader-font-size: 27px; }")
        page.reload()
        expect(pages.nth(0)).to_have_attribute("data-chapter", chapter)
        assert int(pages.nth(0).get_attribute("data-start")) <= offset
        assert int(pages.nth(0).get_attribute("data-end")) > offset
        assert pages.nth(0).locator(".page-copy").evaluate("p => getComputedStyle(p).fontSize") == "27px"
        assert not dimensions(page)["overflows"]
        page.mouse.click(550, 300)
        expect(page.locator(".reader")).to_have_attribute("data-tools", "hidden")
        spread.locator(".page-end button").click()
        expect(pages.nth(0)).to_have_attribute("data-chapter", meta["next_id"])
        expect(pages.nth(1)).to_have_attribute("data-chapter", meta["next_id"])
        expect(page.locator(".reader")).to_have_attribute("data-tools", "hidden")
        browser.close()


@pytest.mark.parametrize("engine", ["chromium", "firefox", "webkit"])
def test_resume_display_and_both_turn_effects(server, engine):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = getattr(playwright, engine).launch()
        context = browser.new_context(viewport={"width": 1200, "height": 800})
        page = context.new_page()
        enroll_browser(page, origin)
        me = context.request.get(origin + "/api/v1/me").json()
        books = context.request.get(origin + "/api/v1/novels").json()["items"]
        by_title = {book["title"]: book for book in books}
        for title in ("한 줄", "달빛 도서관"):
            book = by_title[title]
            chapters = context.request.get(origin + f"/api/v1/novels/{book['id']}/chapters").json()["items"]
            chapter_id = chapters[1 if title == "달빛 도서관" else 0]["id"]
            meta = context.request.get(origin + f"/api/v1/chapters/{chapter_id}").json()
            saved = context.request.put(
                origin + f"/api/v1/progress/{chapter_id}",
                headers={"origin": origin, "x-csrf-token": me["csrf"]},
                data={
                    "content_version": meta["content_version"],
                    "offset_utf16": 0,
                    "expected_chapter_revision": 0,
                    "expected_novel_revision": 0,
                },
            )
            assert saved.ok, saved.text()
        page.reload()
        expect(page.locator(".recent strong")).to_have_text(["달빛 도서관", "한 줄"])
        expect(page.locator(".recent time")).to_have_count(2)
        times = page.locator(".recent time").evaluate_all(
            "nodes => nodes.map(node => Date.parse(node.dateTime))"
        )
        assert times[0] >= times[1]
        for date in page.locator(".recent time").all_inner_texts():
            assert re.fullmatch(r"\d{2}\. \d{2}\. \d{2}\.", date)
        expect(page.locator(".work-progress")).to_have_text(["제2화 읽는 중", "제1화 읽는 중"])
        assert page.locator(".recent a").first.inner_text().startswith("달빛 도서관 · 제2화")
        page.locator(".works .work").filter(has_text="달빛 도서관").click()
        page.get_by_role("link", name="제2화 이어 읽기 0%", exact=True).click()
        expect(page.locator(".page-host > .spread")).to_have_attribute("data-columns", "2")
        page.evaluate("document.documentElement.style.setProperty('--page-turn-duration', '500ms')")
        page.get_by_role("button", name="다음 페이지").click()
        expect(page.locator(".turn-overlay")).to_have_attribute("data-effect", "flip")
        expect(page.locator(".turn-overlay")).to_have_count(0)
        page.get_by_role("button", name="설정", exact=True).click()
        page.get_by_label("넘김 방식").select_option("curl")
        choose_setting(page, "넘김 시간", "500 ms")
        page.get_by_role("button", name="저장", exact=True).click()
        expect(page.get_by_role("dialog", name="읽기 설정")).to_have_count(0)
        expect(page.locator(".page-host > .spread")).to_have_attribute("data-columns", "2")
        page.get_by_role("button", name="이전 페이지").click()
        overlay = page.locator(".turn-overlay")
        expect(overlay).to_have_attribute("data-effect", "curl")
        expect(overlay).to_have_attribute("data-direction", "backward")
        expect(overlay.locator(".turn-leaf")).to_have_attribute(
            "style", re.compile(r"scaleX\([0-9.]+\) skewY\(")
        )
        expect(overlay).to_have_count(0)
        page.reload()
        page.get_by_role("button", name="설정", exact=True).click()
        expect(page.get_by_label("넘김 방식")).to_have_value("curl")
        browser.close()


def test_reading_dates_and_reset_actions(server):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(viewport={"width": 1200, "height": 800})
        page = context.new_page()
        enroll_browser(page, origin)
        me = context.request.get(origin + "/api/v1/me").json()
        for book in context.request.get(origin + "/api/v1/novels").json()["items"]:
            chapter = context.request.get(origin + f"/api/v1/novels/{book['id']}/chapters").json()["items"][0]
            meta = context.request.get(origin + f"/api/v1/chapters/{chapter['id']}/content").json()
            position = meta["lines"][15]["start"] if book["chapter_count"] > 1 else 0
            response = context.request.put(
                origin + f"/api/v1/progress/{chapter['id']}",
                headers={"Origin": origin, "x-csrf-token": me["csrf"]},
                data={
                    "offset_utf16": position,
                    "content_version": meta["content_version"],
                    "expected_chapter_revision": 0,
                    "expected_novel_revision": 0,
                },
            )
            assert response.ok, response.text()
            if book["chapter_count"] > 1:
                second = context.request.get(
                    origin + f"/api/v1/novels/{book['id']}/chapters?offset=1&limit=1"
                ).json()["items"][0]
                completion = context.request.post(
                    origin + f"/api/v1/progress/{second['id']}/completion",
                    headers={"Origin": origin, "x-csrf-token": me["csrf"]},
                    data={"completed": True, "expected_chapter_revision": 0},
                )
                assert completion.ok, completion.text()

        page.reload()
        dates = page.locator(".recent time")
        expect(dates).to_have_count(2)
        right_edges = dates.evaluate_all("nodes => nodes.map(node => node.getBoundingClientRect().right)")
        assert abs(right_edges[0] - right_edges[1]) <= 1
        recent_url = origin + "/api/v1/novels?recent=true&limit=8"

        def incomplete_reading_record(route):
            response = route.fetch()
            result = response.json()
            for item in result["items"]:
                if item["title"] == "달빛 도서관":
                    item.update(updated_at=None, progress_pct=None)
            route.fulfill(response=response, json=result)

        page.route(recent_url, incomplete_reading_record)
        page.reload()
        incomplete = page.locator(".recent a").filter(has_text="달빛 도서관")
        expect(incomplete).to_be_visible()
        expect(incomplete.locator("time, .recent-percent")).to_have_count(0)
        expect(page.locator(".recent a").filter(has_text="한 줄").locator(".recent-percent")).to_have_text(
            "0%"
        )
        page.unroute(recent_url, incomplete_reading_record)
        page.locator(".works .work").filter(has_text="달빛 도서관").click()
        expect(page.locator(".book-last-read time")).to_have_count(1)
        recorded = page.locator(".chapter-list time")
        expect(recorded).to_have_count(2)
        states = page.locator(".chapter-list .chapter-state")
        expect(states.nth(0)).to_contain_text("읽는 중")
        expect(states.nth(1)).to_have_text("읽음")
        edges = recorded.evaluate_all("nodes => nodes.map(node => node.getBoundingClientRect().right)")
        assert abs(edges[0] - edges[1]) <= 1
        expect(page.get_by_role("link", name="1", exact=True)).to_be_visible()
        book_reset = page.locator(".topbar").get_by_role("button", name="읽기 초기화", exact=True)
        expect(page.locator(".book-summary").get_by_role("button", name="읽기 초기화")).to_have_count(0)
        expect(page.locator(".topbar").get_by_role("button", name="작품 스캔")).to_have_count(0)
        book_reset.click()
        page.get_by_role("button", name="취소", exact=True).click()
        percent = states.nth(0).inner_text().split()[-1]
        expect(page.get_by_role("link", name=f"제1화 이어 읽기 {percent}", exact=True)).to_be_visible()
        book_reset.click()
        page.get_by_role("button", name="초기화", exact=True).click()
        expect(page.get_by_role("link", name="첫 회차 읽기", exact=True)).to_be_visible()
        expect(page.locator(".chapter-list time")).to_have_count(0)
        expect(book_reset).to_be_disabled()
        page.get_by_role("link", name="YEOBAEK 서재").click()
        expect(page.locator(".recent strong")).to_have_text(["한 줄"])
        expect(page.get_by_role("button", name="전체 읽기 초기화", exact=True)).to_have_count(0)
        page.get_by_role("link", name="사용자 설정", exact=True).click()
        expect(page).to_have_url(origin + "/settings")
        expect(page.get_by_role("heading", name="사용자 설정", exact=True)).to_be_visible()
        expect(page.get_by_role("region", name="계정").get_by_role("button", name="로그아웃")).to_be_visible()
        page.get_by_role("button", name="읽기 설정", exact=True).click()
        reading_settings = page.get_by_role("dialog", name="읽기 설정")
        reading_settings.get_by_label("테마", exact=True).select_option("light")
        reading_settings.get_by_role("button", name="저장", exact=True).click()
        expect(reading_settings).to_have_count(0)
        expect(page.locator("html")).to_have_attribute("data-reader-theme", "light")
        page.reload()
        expect(page.get_by_role("heading", name="사용자 설정", exact=True)).to_be_visible()
        page.get_by_role("button", name="전체 읽기 초기화", exact=True).click()
        reset = page.get_by_role("dialog", name="전체 읽기 기록 초기화")
        reset.get_by_role("button", name="취소", exact=True).click()
        expect(reset).to_have_count(0)
        assert context.request.get(origin + "/api/v1/novels?recent=true").json()["items"]
        page.get_by_role("button", name="전체 읽기 초기화", exact=True).click()
        reset.get_by_role("button", name="초기화", exact=True).click()
        expect(page.locator("#app-status")).to_have_text("읽기 기록을 초기화했습니다.")
        expect(page).to_have_url(origin + "/settings")
        assert context.request.get(origin + "/api/v1/settings").json()["settings"]["theme"] == "light"
        page.get_by_role("link", name="YEOBAEK 서재").click()
        expect(page.locator(".recent")).to_have_count(0)
        expect(page.locator(".works .work")).to_have_count(2)
        expect(page.locator(".topbar")).to_have_css("background-color", "rgb(20, 20, 20)")
        open_book(page)
        expect(page.locator("#app > .reader")).to_have_css("background-color", "rgb(235, 232, 223)")
        browser.close()


def test_reading_storage_recovers_without_interruption(server):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = playwright.webkit.launch()
        context = browser.new_context(viewport={"width": 820, "height": 1180}, is_mobile=True, has_touch=True)
        page = context.new_page()
        enroll_browser(page, origin)
        failed = set()
        fail_progress = False

        def intermittent(route):
            if fail_progress and route.request.method == "PUT":
                failed.add(route.request.url)
                route.fulfill(status=503, json={"error": "temporary"})
            else:
                route.continue_()

        page.route("**/api/v1/progress/**", intermittent)
        chapter = open_book(page)
        wait_for_progress(context, origin, chapter, lambda item: item["offset_utf16"] == 0)
        fail_progress = True
        with page.expect_response(
            lambda response: response.status == 503 and response.request.method == "PUT",
            timeout=12_000,
        ):
            page.get_by_role("button", name="다음 페이지").click()
        leaf = page.locator(".reader-page[data-chapter]").first
        saved_offset = int(leaf.get_attribute("data-start"))
        assert saved_offset > 0
        expect(page.locator(".reader-toast")).to_be_hidden()
        expect(page.locator(".progress-status")).to_have_count(0)

        fail_progress = False
        page.evaluate("window.dispatchEvent(new Event('online'))")
        wait_for_progress(context, origin, chapter, lambda item: item["offset_utf16"] == saved_offset)
        expect(leaf).to_have_attribute("data-start", str(saved_offset))

        # A failed request can also finish silently after a full page reload.
        fail_progress = True
        with page.expect_response(
            lambda response: response.status == 503 and response.request.method == "PUT",
            timeout=12_000,
        ):
            page.get_by_role("button", name="다음 페이지").click()
        final_offset = int(leaf.get_attribute("data-start"))
        assert final_offset > saved_offset
        fail_progress = False
        page.reload()
        wait_for_progress(context, origin, chapter, lambda item: item["offset_utf16"] == final_offset)
        expect(page.locator(".reader-toast")).to_be_hidden()
        assert failed
        browser.close()


def test_ipad_home_screen_metadata_and_explicit_turn_effect(server):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = playwright.webkit.launch()
        page = browser.new_page(
            viewport={"width": 820, "height": 1180}, is_mobile=True, has_touch=True, reduced_motion="reduce"
        )
        enroll_browser(page, origin)
        expect(page.locator("meta[name=apple-mobile-web-app-capable]")).to_have_attribute("content", "yes")
        expect(page.locator("meta[name=apple-mobile-web-app-title]")).to_have_attribute("content", "YEOBAEK")
        touch_icon = page.locator("link[rel=apple-touch-icon]")
        expect(touch_icon).to_have_attribute("sizes", "180x180")
        expect(touch_icon).to_have_attribute("href", "/static/icons/yeobaek-180.png")
        manifest = page.locator("link[rel=manifest]").get_attribute("href")
        response = page.request.get(origin + manifest)
        assert response.ok and response.headers["content-type"].startswith("application/manifest+json")
        app_manifest = response.json()
        assert app_manifest["display"] == "standalone"
        assert app_manifest["name"] == "YEOBAEK"
        assert app_manifest["theme_color"] == app_manifest["background_color"] == "#141414"
        assert [(icon["sizes"], icon["purpose"]) for icon in app_manifest["icons"]] == [
            ("192x192", "any"), ("512x512", "any"), ("1024x1024", "any"), ("512x512", "maskable")
        ]
        for icon in app_manifest["icons"]:
            assert page.request.get(origin + icon["src"]).headers["content-type"] == "image/png"

        open_book(page)
        page.get_by_role("button", name="설정", exact=True).click()
        preview = page.get_by_role("button", name="효과 미리보기", exact=True)
        preview.scroll_into_view_if_needed()
        expect(page.get_by_text("현재 기기의 동작 줄이기에 따라 페이지가 즉시 전환됩니다.")).to_be_visible()
        preview.click()
        expect(page.locator(".motion-preview .turn-overlay")).to_be_attached()
        expect(page.locator(".motion-preview .turn-overlay")).to_have_count(0)

        page.get_by_role("button", name="이 기기에서 효과 켜기", exact=True).click()
        expect(page.get_by_role("dialog", name="읽기 설정")).to_have_count(0)
        page.reload()
        spread = page.locator(".page-host > .spread")
        expect(spread).to_have_attribute("data-columns", "1")
        page.get_by_role("button", name="다음 페이지", exact=True).click()
        expect(page.locator(".page-host .turn-overlay")).to_be_attached()
        expect(page.locator(".page-host .turn-overlay")).to_have_count(0)
        browser.close()


def test_ipad_settings_footer_padding_and_stable_page(server):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = playwright.webkit.launch()
        context = browser.new_context(viewport={"width": 820, "height": 1180}, is_mobile=True, has_touch=True)
        page = context.new_page()
        page.add_init_script("""Object.defineProperty(navigator, 'standalone', { get: () => true })""")
        enroll_browser(page, origin)
        put_settings(context, origin, line_height=1.53, duration=251)
        open_book(page)
        page_box = page.locator(".page-host .reader-page[data-start]").first
        before_end = int(page_box.get_attribute("data-end"))
        assert page_box.evaluate("element => getComputedStyle(element).paddingTop") == "24px"
        page_box.evaluate("element => { window.firstLeaf = element; }")

        def open_panel():
            page.get_by_role("button", name="설정", exact=True).click()
            panel = page.get_by_role("dialog", name="읽기 설정")
            expect(panel).to_be_visible()
            return panel

        panel = open_panel()
        assert page.locator(".reader").evaluate("element => element.inert")
        expect(panel.locator("input,textarea,[contenteditable]")).to_have_count(0)
        assert (
            max(panel.locator("select").evaluate_all("nodes => nodes.map(node => node.options.length)")) <= 6
        )
        page.evaluate("""() => {
          Object.defineProperty(window.visualViewport, 'height', { configurable: true, value: 480 });
          Object.defineProperty(window.visualViewport, 'offsetTop', { configurable: true, value: 115 });
          window.visualViewport.dispatchEvent(new Event('resize'));
        }""")
        scroll_area = panel.locator(".settings-scroll")
        scroll_area.evaluate("element => { element.scrollTop = element.scrollHeight; }")
        for label in ("저장", "기본값 복원", "닫기"):
            assert panel.get_by_role("button", name=label, exact=True).evaluate("""button => {
              const box = button.getBoundingClientRect();
              return box.top > 115 && box.bottom < 595 && button.contains(document.elementFromPoint(
                box.left + box.width / 2, box.top + box.height / 2));
            }"""), label
        panel.get_by_role("button", name="기본값 복원", exact=True).tap()
        expect(panel.get_by_role("status")).to_have_text("기본값을 불러왔습니다. 저장하면 적용됩니다.")
        panel.get_by_role("button", name="닫기", exact=True).tap()
        expect(panel).to_have_count(0)
        assert page_box.evaluate(
            "element => element === window.firstLeaf && !element.closest('.reader').inert"
        )

        panel = open_panel()
        panel.get_by_label("넘김 방식").select_option("curl")
        panel.get_by_role("button", name="저장", exact=True).tap()
        expect(panel).to_have_count(0)
        assert page_box.evaluate("element => element === window.firstLeaf")
        saved = context.request.get(origin + "/api/v1/settings").json()["settings"]
        assert saved["line_height"] == 1.53 and saved["duration"] == 251

        panel = open_panel()
        panel.get_by_role("button", name="상하 여백 · 자동", exact=True).tap()
        picker = page.get_by_role("dialog", name="상하 여백", exact=True)
        expect(picker.get_by_role("option").first).to_have_text("자동")
        expect(picker.get_by_role("option").last).to_have_text("64 px")
        wheel = picker.get_by_role("listbox")
        wheel.evaluate("node => { node.scrollTop = node.scrollHeight; }")
        expect(picker.get_by_role("option", selected=True)).to_have_text("64 px")
        picker.get_by_role("button", name="뒤로", exact=True).tap()
        expect(panel.get_by_role("button", name="상하 여백 · 자동", exact=True)).to_be_visible()
        choose_setting(page, "상하 여백", "0 px")
        panel.get_by_role("button", name="저장", exact=True).tap()
        expect(panel).to_have_count(0)
        expect(page_box).to_have_css("padding-top", "0px")
        expect(page_box).to_have_css("padding-left", "24px")
        assert int(page_box.get_attribute("data-end")) >= before_end
        assert context.request.get(origin + "/api/v1/settings").json()["settings"]["vertical_padding"] == 0
        browser.close()


@pytest.mark.parametrize("columns", [1, 2])
def test_paged_chapter_end_action_and_clean_terminal_notice(server, columns):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = playwright.webkit.launch()
        context = browser.new_context(
            viewport={"width": 1180, "height": 820}, is_mobile=True, has_touch=True, reduced_motion="reduce"
        )
        page = context.new_page()
        enroll_browser(page, origin)
        put_settings(context, origin, mode="single" if columns == 1 else "double")
        page.get_by_role("link", name="달빛 도서관 14화").click()
        page.get_by_role("link", name="2", exact=True).click()
        spread = page.locator(".page-host > .spread")
        expect(spread).to_have_attribute("data-columns", str(columns))
        expect(spread.locator(".page-end")).to_have_count(0)
        page.get_by_role("button", name="이전 페이지", exact=True).tap()
        expect(page.locator(".reader-label")).to_have_text("달빛 도서관 · 1")
        next_chapter = spread.get_by_role("button", name="다음 화", exact=True)
        expect(next_chapter).to_be_visible()
        assert next_chapter.evaluate("""button => {
          const leaf = button.closest('.reader-page');
          const text = leaf.querySelector('.page-copy').getBoundingClientRect();
          const box = button.getBoundingClientRect();
          return text.bottom <= box.top && leaf.getBoundingClientRect().bottom - box.bottom < 30;
        }""")
        next_chapter.tap()
        expect(page.locator(".reader-label")).to_have_text("달빛 도서관 · 2")

        page.goto(origin)
        page.get_by_role("link", name="한 줄 1화").click()
        page.get_by_role("link", name="한 줄", exact=True).click()
        expect(spread.locator(".page-end")).to_have_count(0)
        page.get_by_role("button", name="다음 페이지", exact=True).tap()
        expect(page.locator("#app-status")).to_have_text("작품 끝입니다.")
        browser.close()


def test_account_security_forms(server, auth_clock):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = playwright.webkit.launch()
        page = browser.new_page(viewport={"width": 820, "height": 1180}, is_mobile=True, has_touch=True)
        secret = enroll_browser(page, origin, auth_clock.now)
        page.get_by_role("link", name="사용자 설정", exact=True).tap()
        security = page.get_by_role("region", name="계정 보안")
        security.get_by_role("button", name="비밀번호 변경", exact=True).tap()
        security.get_by_label("현재 비밀번호", exact=True).fill(PASSWORD)
        auth_clock.now += 30
        security.get_by_label("현재 인증 앱 코드", exact=True).fill(pyotp.TOTP(secret).at(auth_clock.now))
        new_password = PASSWORD + " renewed"
        security.get_by_label("새 비밀번호", exact=True).fill(new_password)
        security.get_by_label("새 비밀번호 확인", exact=True).fill(new_password)
        security.get_by_role("button", name="비밀번호 저장", exact=True).tap()
        expect(page.locator("#app-status")).to_contain_text("비밀번호를 변경했습니다.")
        expect(security.locator('input[type="password"]')).to_have_count(0)
        security.get_by_role("button", name="인증 앱 변경", exact=True).tap()
        expect(security.get_by_role("img", name="인증 앱 등록용 QR 코드")).to_be_visible()
        expect(security.locator('input[type="password"]')).to_have_count(0)
        auth_clock.now += 30
        security.get_by_label("기존 인증 앱 코드", exact=True).fill(pyotp.TOTP(secret).at(auth_clock.now))
        new_secret = security.locator(".account-totp-key").inner_text()
        assert new_secret != secret
        security.get_by_label("새 인증 앱 코드", exact=True).fill(pyotp.TOTP(new_secret).at(auth_clock.now))
        security.get_by_role("button", name="인증 앱 등록 완료", exact=True).tap()
        expect(security.locator(".codes li")).to_have_count(10)
        security.get_by_role("button", name="저장했어요", exact=True).tap()
        expect(security.locator(".codes")).to_have_count(0)
        expect(page.locator("#app-status")).to_contain_text("인증 앱을 등록했습니다.")
        page.reload()
        expect(security.get_by_role("button", name="인증 앱 변경", exact=True)).to_be_visible()
        security.get_by_role("button", name="복구 코드 재발급", exact=True).tap()
        auth_clock.now += 30
        security.get_by_label("현재 인증 앱 코드", exact=True).fill(pyotp.TOTP(new_secret).at(auth_clock.now))
        security.get_by_role("button", name="새 복구 코드 발급", exact=True).tap()
        expect(security.locator(".codes li")).to_have_count(10)
        security.get_by_role("button", name="저장했어요", exact=True).tap()
        browser.close()


def test_shelf_manual_scan_refreshes_the_visible_list(server):
    origin, config = server
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        enroll_browser(page, origin)
        category_tabs = page.get_by_role("navigation", name="작품 분류")
        expect(category_tabs).to_be_hidden()
        book = config.library / "새 작품"
        book.mkdir()
        new_book = book / "1.txt"
        new_book.write_text("합성 본문\n", encoding="utf-8")
        (book / "metadata.json").write_text('{"category":"새 분류"}', encoding="utf-8")
        expect(page.get_by_role("link", name="새 작품 1화", exact=True)).to_have_count(0)
        page.get_by_role("button", name="작품 스캔", exact=True).click()
        toast = page.locator("#app-status")
        expect(toast).to_have_text("작품 목록을 갱신했습니다.")
        expect(toast).to_have_css("position", "fixed")
        expect(page.get_by_role("link", name="새 작품 1화", exact=True)).to_be_visible()
        expect(category_tabs.get_by_role("button")).to_have_text(["전체", "새 분류"])
        expect(page.get_by_text("전체 작품 3개", exact=True)).to_be_visible()
        heading = page.get_by_role("heading", name="전체 작품")
        before = heading.bounding_box()["y"]
        expect(toast).to_be_hidden(timeout=4500)
        assert heading.bounding_box()["y"] == before
        new_book.unlink()
        page.get_by_role("button", name="작품 스캔", exact=True).click()
        expect(page.get_by_role("link", name="새 작품 1화", exact=True)).to_have_count(0)
        expect(category_tabs).to_be_hidden()
        expect(page.get_by_text("전체 작품 2개", exact=True)).to_be_visible()
        browser.close()


def test_search_preserves_composition_focus_and_existing_cards(server):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = playwright.webkit.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        enroll_browser(page, origin)
        search = page.get_by_role("searchbox", name="작품 검색")
        old_card = page.locator(".works").get_by_role("link", name="달빛 도서관 14화", exact=True)
        old_card.evaluate("card => { window.oldCard = card; }")
        search.evaluate("input => { window.originalSearch = input; }")
        requests = []
        search_api = re.compile(r"/api/v1/novels\?q=[^&]+")
        page.route(search_api, lambda request: requests.append(request))
        search.focus()
        search.dispatch_event("compositionstart")
        for value in ("ㄷ", "다", "달", "달ㅂ", "달빛"):
            search.evaluate(
                """(input, value) => {
                input.value = value;
                input.dispatchEvent(new InputEvent('input', {bubbles: true, isComposing: true}));
            }""",
                value,
            )
        page.wait_for_timeout(500)
        assert not requests
        assert search.evaluate("input => input === window.originalSearch && input === document.activeElement")
        expect(search).to_have_value("달빛")
        expect(page.get_by_role("heading", name="전체 작품")).to_be_visible()
        expect(page.get_by_role("link", name="한 줄 1화", exact=True)).to_be_visible()
        with page.expect_request(search_api):
            search.dispatch_event("compositionend", {"data": "달빛"})
        expect(page.get_by_role("link", name="한 줄 1화", exact=True)).to_be_visible()
        assert len(requests) == 1
        requests.pop().continue_()
        expect(page.get_by_role("heading", name="검색 결과")).to_be_visible()
        expect(page.get_by_role("link", name="한 줄 1화", exact=True)).to_have_count(0)
        assert old_card.evaluate("card => card === window.oldCard")
        assert search.evaluate("input => input === window.originalSearch && input === document.activeElement")
        browser.close()


def test_phone_header_groups_actions_and_keeps_search_full_width(server):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = playwright.webkit.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        enroll_browser(page, origin)
        header = page.locator(".topbar")
        menu = header.locator("summary")
        nav = header.get_by_role("navigation", name="서재 메뉴", include_hidden=True)
        search = header.get_by_role("search")
        expect(menu).to_be_visible()
        expect(nav).to_be_hidden()
        header_box = header.bounding_box()
        search_box = search.bounding_box()
        menu_box = menu.bounding_box()
        assert search_box["width"] == header_box["width"]
        assert search_box["y"] >= menu_box["y"] + menu_box["height"]

        menu.tap()
        expect(nav).to_be_visible()
        expect(nav.get_by_text("작품 스캔", exact=True)).to_be_visible()
        manage = nav.get_by_role("button", name="라이브러리 관리", exact=True)
        manage.tap()
        dialog = page.get_by_role("dialog", name="라이브러리 관리")
        dialog.get_by_role("button", name="닫기").tap()
        expect(manage).to_be_focused()
        page.keyboard.press("Escape")
        expect(nav).to_be_hidden()
        expect(menu).to_be_focused()

        menu.tap()
        page.get_by_role("heading", name="내 서재").tap(position={"x": 8, "y": 8})
        expect(nav).to_be_hidden()
        page.set_viewport_size({"width": 320, "height": 700})
        menu.tap()
        expect(nav.get_by_role("link", name="사용자 설정")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
        nav.get_by_role("link", name="사용자 설정").tap()
        expect(page.get_by_role("heading", name="사용자 설정")).to_be_visible()
        expect(nav).to_be_hidden()

        for width in (820, 1200):
            page.set_viewport_size({"width": width, "height": 820})
            expect(menu).to_be_hidden()
            expect(nav.get_by_role("button", name="새로고침")).to_be_visible()
            assert abs(search.bounding_box()["y"] - nav.bounding_box()["y"]) <= 1
        browser.close()


def test_home_and_reader_reload_controls_in_standalone_view(server):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = playwright.webkit.launch()
        page = browser.new_page(viewport={"width": 1080, "height": 768}, is_mobile=True, has_touch=True)
        page.add_init_script("Object.defineProperty(navigator, 'standalone', {get: () => true})")
        enroll_browser(page, origin)
        expect(page.get_by_text("전체 작품 2개", exact=True)).to_be_visible()
        home = page.locator(".topbar")
        expect(home.get_by_role("link", name="YEOBAEK 서재").locator("img")).to_be_visible()
        for label in ("작품 스캔", "새로고침"):
            expect(home.get_by_role("button", name=label, exact=True).locator("svg")).to_be_visible()
        expect(page.get_by_role("link", name="사용자 설정", exact=True).locator("svg")).to_be_visible()
        expect(page.get_by_role("button", name="로그아웃", exact=True).locator("svg")).to_be_visible()
        requests = []
        page.on("request", lambda request: requests.append(request.url) if request.method == "POST" else None)
        with page.expect_navigation():
            home.get_by_role("button", name="새로고침", exact=True).tap()
        expect(page.get_by_text("전체 작품 2개", exact=True)).to_be_visible()
        assert not any(url.endswith("/library/rescan") for url in requests)

        page.get_by_role("link", name="사용자 설정", exact=True).click()
        expect(page.get_by_role("heading", name="사용자 설정")).to_be_visible()
        for label in ("작품 스캔", "새로고침", "로그아웃"):
            expect(home.get_by_role("button", name=label, exact=True)).to_be_visible()
        page.get_by_role("link", name="YEOBAEK 서재").click()
        open_book(page)
        expect(home).to_have_count(0)
        bar = page.locator(".reader-bar")
        refresh = bar.get_by_role("button", name="새로고침", exact=True)
        expect(refresh.locator("svg")).to_be_visible()
        assert refresh.bounding_box()["x"] < bar.get_by_role("button", name="설정").bounding_box()["x"]
        leaf = page.locator(".page-host .reader-page[data-start]").first
        page.get_by_role("button", name="다음 페이지").tap()
        expect(leaf).not_to_have_attribute("data-start", "0")
        offset = leaf.get_attribute("data-start")
        with page.expect_event("domcontentloaded"):
            refresh.tap()
        expect(leaf).to_have_attribute("data-start", offset)
        assert not page.evaluate("Boolean(history.state?.readerRefresh)")
        browser.close()


def test_shelf_waits_for_recent_and_covers_before_replacing_page(server):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 390, "height": 844})
        enroll_browser(page, origin)
        page.locator(".topbar-toggle").click()
        page.get_by_role("link", name="사용자 설정").click()
        settings = page.get_by_role("heading", name="사용자 설정", exact=True)
        expect(settings).to_be_visible()
        calls = []
        page.on("request", lambda req: calls.append(req.url) if "/api/v1/" in req.url else None)
        recent, covers = [], []

        def add_cover(route):
            response = route.fetch()
            data = response.json()
            data["items"][0]["cover"] = True
            route.fulfill(response=response, json=data)

        page.route("**/novels?recent=true&limit=8", recent.append)
        page.route(re.compile(r"/novels\?q=.*include_shelf=true"), add_cover)
        page.route("**/novels/*/cover", covers.append)
        with page.expect_request("**/novels?recent=true&limit=8"):
            page.get_by_role("link", name="YEOBAEK 서재").click()
        expect(settings).to_be_visible()
        with page.expect_request("**/novels/*/cover"):
            recent.pop().continue_()
        expect(settings).to_be_visible()
        covers.pop().fulfill(path="app/static/icons/yeobaek-192.png", content_type="image/png")
        expect(page.locator(".shelf-count")).to_have_text("전체 작품 2개")
        assert page.locator(".works img").evaluate("img => img.complete && img.naturalWidth > 0")
        expect(page.locator(".work").first.locator(".cover span")).to_be_hidden()
        assert len(calls) == 3  # Works with shelf metadata, recent reads, one cover.

        first_title = page.locator(".work strong").first.inner_text()
        # Filtered shelves skip recent reads. A stalled cover cannot block navigation.
        page.locator(".topbar-toggle").click()
        page.get_by_role("link", name="사용자 설정").click()
        expect(settings).to_be_visible()
        calls.clear()
        search = page.get_by_role("searchbox", name="작품 검색")
        search.fill("한 줄" if "달빛" in first_title else "달빛")
        with page.expect_request("**/novels/*/cover"):
            search.press("Enter")
        expect(page.get_by_role("heading", name="검색 결과")).to_be_visible()
        expect(page.locator(".cover span")).to_be_hidden()
        covers.pop().fulfill(status=404)
        expect(page.locator(".cover span")).to_be_visible()
        assert len(calls) == 2
        browser.close()


def test_admin_user_management_and_metadata_review(server):
    origin, config = server
    book = config.library / "달빛 도서관"
    (book / "metadata.json").write_text(
        json.dumps(
            {
                "title": "검수용 도서관",
                "author": "미리보기 작가",
                "category": "무협",
                "status": "완결",
                "description": "작품 소개 검수용 문장입니다.",
                "cover": "featured.png",
            }
        ),
        encoding="utf-8",
    )
    Image.new("RGB", (8, 8), "#c89243").save(book / "featured.png")
    with sync_playwright() as playwright:
        browser = playwright.webkit.launch()
        context = browser.new_context(viewport={"width": 820, "height": 1180}, is_mobile=True, has_touch=True)
        page = context.new_page()
        enroll_browser(page, origin)
        page.get_by_role("button", name="작품 스캔", exact=True).tap()
        expect(page.get_by_text("작품 목록을 갱신했습니다.")).to_be_visible()
        page.get_by_role("link", name=re.compile("검수용 도서관")).tap()
        expect(page.get_by_role("heading", name="검수용 도서관")).to_be_visible()
        expect(page.locator(".book-summary")).to_contain_text("미리보기 작가 · 무협 · 완결")
        expect(page.locator(".book-description")).to_have_text("작품 소개 검수용 문장입니다.")
        expect(page.locator(".book-summary .cover img")).to_have_js_property("naturalWidth", 8)
        page.get_by_role("link", name="사용자 관리", exact=True).tap()
        expect(page.get_by_role("heading", name="사용자 관리")).to_be_visible()
        page.get_by_label("새 사용자 아이디").fill("review-reader")
        page.get_by_label("초기 비밀번호").fill(PASSWORD)
        page.get_by_role("button", name="계정 생성").tap()
        row = page.locator(".admin-user-list li").filter(has_text="review-reader")
        expect(row.get_by_role("combobox")).to_have_value("reader")
        row.get_by_role("combobox").select_option("admin")
        row.get_by_role("button", name="권한 저장").tap()
        expect(
            page.get_by_role("status").filter(has_text="review-reader의 권한을 변경했습니다.")
        ).to_be_visible()
        page.reload()
        expect(row.get_by_role("combobox")).to_have_value("admin")
        other = browser.new_page()
        other.goto(origin + "/login")
        other.get_by_label("아이디").fill("review-reader")
        other.get_by_label("비밀번호").fill(PASSWORD)
        other.get_by_role("button", name="로그인", exact=True).click()
        expect(other.get_by_role("heading", name="인증 앱 등록")).to_be_visible()
        other.get_by_role("button", name="등록 키 표시").click()
        secret = other.locator("#auth-root code").inner_text()
        other.get_by_label("6자리 인증 코드").fill(pyotp.TOTP(secret).now())
        other.get_by_role("button", name="확인", exact=True).click()
        other.get_by_role("link", name="서재로 이동").click()
        other.get_by_role("link", name="사용자 관리").click()
        expect(other.locator(".admin-user-list li").filter(has_text="review-reader")).to_contain_text(
            "현재 로그인 계정"
        )
        browser.close()


def test_reader_navigation_and_device_profile(server):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 820, "height": 1000}, reduced_motion="reduce")
        page.add_init_script("""Object.defineProperty(navigator, 'wakeLock', {value: {
          request: async () => { window.keptAwake = true; return {
            addEventListener() {}, release: async () => { window.keptAwake = false; }
          }; }
        }})""")
        enroll_browser(page, origin)
        chapter = open_book(page)
        button = page.get_by_role("button", name="이동 및 책갈피")
        button.click()
        page.get_by_role("button", name="현재 위치 저장").click()
        expect(page.get_by_text("현재 위치를 저장했습니다.")).to_be_visible()
        page.get_by_label("회차 번호").fill("3")
        page.get_by_role("button", name="회차 이동").click()
        expect(page.locator(".reader-label")).to_have_text("달빛 도서관 · 3")
        button.click()
        page.get_by_role("button", name="이전 위치로 · 제1화 · 0%").click()
        expect(page).to_have_url(origin + "/read/" + chapter)
        button.click()
        page.get_by_label("회차 진행률").fill("85")
        with page.expect_request(re.compile(r"/chapters/[0-9a-f]+/content\?")):
            page.get_by_role("button", name="위치 이동").click()
        expect(button).to_have_text("85%")
        button.click()
        page.locator(".bookmark-list").get_by_role("button", name="제1화 · 0%", exact=True).click()
        expect(button).to_have_text("0%")
        page.get_by_role("button", name="설정", exact=True).click()
        page.get_by_label("독서 프리셋").select_option("sleep")
        page.get_by_label("현재 회차", exact=True).select_option("true")
        page.get_by_label("화면 꺼짐 방지", exact=True).select_option("true")
        page.get_by_role("button", name="저장", exact=True).click()
        expect(page.locator("html")).to_have_attribute("data-reader-theme", "black")
        assert page.evaluate("window.keptAwake === true")
        page.mouse.click(410, 350)
        expect(page.locator(".reading-info")).to_have_text("제1화")
        expect(page.locator(".reading-info")).to_be_visible()
        page.keyboard.press("Escape")
        page.get_by_role("link", name="회차 목록").click()
        expect(page.locator(".chapter-list")).to_be_visible()
        assert page.evaluate("window.keptAwake === false")
        browser.close()


def test_shelf_management_on_phone(server):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = playwright.webkit.launch()
        page = browser.new_page(viewport={"width": 375, "height": 812}, is_mobile=True, has_touch=True)
        enroll_browser(page, origin)
        star = page.get_by_role("button", name="한 줄 즐겨찾기")
        first = page.locator(".works .work").first
        expect(first).to_contain_text("달빛 도서관")
        calls = []
        page.on("request", lambda req: calls.append(req.method) if "/api/v1/novels" in req.url else None)
        for pressed in ("true", "false", "true"):
            with page.expect_response("**/shelf"):
                star.tap()
            expect(star).to_have_attribute("aria-pressed", pressed)
            expect(first).to_contain_text("달빛 도서관")
        assert calls == ["PATCH"] * 3
        page.reload()
        expect(first).to_contain_text("한 줄")
        page.get_by_role("link", name="한 줄 1화").tap()
        expect(page.get_by_role("button", name="작품 관리")).to_have_count(0)
        expect(page.get_by_label("읽기 상태")).to_be_hidden()
        expect(page.locator(".book-info .favorite")).to_have_attribute("aria-pressed", "true")
        page.locator(".book-info .favorite").tap()
        expect(page.locator(".book-info .favorite")).to_have_attribute("aria-pressed", "false")
        hide = page.get_by_role("button", name="이어 읽기 숨기기")
        expect(hide).to_be_hidden()
        page.locator(".topbar-toggle").tap()
        hide.tap()
        page.locator(".topbar-toggle").tap()
        expect(page.get_by_role("button", name="이어 읽기 표시")).to_be_visible()
        page.get_by_role("link", name="YEOBAEK 서재").tap()
        expect(first).to_contain_text("달빛 도서관")
        page.get_by_role("button", name="필터 · 정렬").tap()
        dialog = page.get_by_role("dialog", name="필터 · 정렬")
        expect(dialog).to_be_visible()
        expect(dialog.get_by_role("radio", name="제목순")).to_be_checked()
        dialog.get_by_text("최근 추가순").tap()
        dialog.get_by_label("즐겨찾기만").check()
        dialog.get_by_role("button", name="완료").tap()
        expect(dialog).to_be_hidden()
        expect(page.locator(".filter-count")).to_have_text("2")
        expect(page.get_by_text("조건에 맞는 작품이 없습니다.")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()


@pytest.mark.parametrize("width", [390, 1180])
def test_reader_back_follows_book_hierarchy(server, width):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = playwright.webkit.launch()
        page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=True, has_touch=True,
                                reduced_motion="reduce")
        enroll_browser(page, origin)
        open_book(page)
        page.get_by_role("button", name="다음 회차").click()
        expect(page.locator(".reader-label")).to_have_text("달빛 도서관 · 2")
        second = page.url
        page.go_back()
        expect(page.locator(".chapter-list")).to_be_visible()
        if width < 600:
            title = page.locator(".chapter-title").first
            title.evaluate("(el) => el.textContent = '001장 - 낯선 곳에서 만난 이야기 '.repeat(5)")
            expect(title).to_have_css("text-overflow", "ellipsis")
            assert title.evaluate("el => el.scrollWidth > el.clientWidth && el.scrollHeight <= el.clientHeight")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        else:
            expect(page.get_by_role("button", name="이어 읽기 숨기기")).to_be_visible()
        page.go_back()
        expect(page.locator(".shelf")).to_be_visible()
        page.locator(".recent a").first.click()
        expect(page.locator(".reader-label")).to_have_text("달빛 도서관 · 2")
        expect(page).to_have_url(second)
        page.get_by_role("link", name="회차 목록").click()
        expect(page.locator(".chapter-list")).to_be_visible()
        page.go_back()
        expect(page.locator(".shelf")).to_be_visible()
        browser.close()


def test_unpin_before_loading_more_keeps_all_books(server):
    origin, config = server
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        enroll_browser(page, origin)
        with page.expect_response("**/shelf"):
            page.get_by_role("button", name="한 줄 즐겨찾기").click()
        for i in range(100):
            (config.library / f"가{i:03}.txt").write_text("본문", encoding="utf-8")
        page.get_by_role("button", name="작품 스캔", exact=True).click()
        works = page.locator(".works .work")
        expect(works).to_have_count(100)
        expect(works.first).to_contain_text("한 줄")
        page.get_by_role("button", name="한 줄 즐겨찾기").click()
        page.get_by_role("button", name="작품 더 보기").click()
        expect(works).to_have_count(102)
        expect(works.first).to_contain_text("한 줄")
        expect(works.nth(100)).to_contain_text("가099")
        expect(works.last).to_contain_text("달빛 도서관")
        browser.close()


def test_shelf_filter_keyboard_and_reset(server):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        enroll_browser(page, origin)
        page.goto(origin + "/?q=달빛&category=판타지&sort=recent&favorites=true")
        trigger = page.get_by_role("button", name="필터 · 정렬")
        trigger.press("Enter")
        dialog = page.get_by_role("dialog", name="필터 · 정렬")
        expect(dialog.get_by_role("radio", name="최근 읽은 순")).to_be_focused()
        page.keyboard.press("ArrowDown")
        expect(dialog.get_by_role("radio", name="최근 추가순")).to_be_checked()
        expect(page).to_have_url(re.compile("sort=added"))
        dialog.get_by_role("button", name="초기화").click()
        expect(dialog.get_by_role("radio", name="제목순")).to_be_checked()
        expect(dialog.get_by_label("즐겨찾기만")).not_to_be_checked()
        expect(page.locator(".filter-count")).to_be_hidden()
        assert page.evaluate("Object.fromEntries(new URLSearchParams(location.search))") == {
            "q": "달빛", "category": "판타지",
        }
        page.keyboard.press("Escape")
        expect(dialog).to_be_hidden()
        expect(trigger).to_be_focused()
        browser.close()


@pytest.mark.parametrize("engine,width", [("chromium", 1280), ("webkit", 360)])
def test_live_book_search_and_chapter_jump(server, engine, width):
    origin, config = server
    book = config.library / "장편"
    book.mkdir()
    (book / "metadata.json").write_text('{"author":"새벽별"}', encoding="utf-8")
    Image.new("RGB", (12, 16), "#c89243").save(book / "cover.png")
    (book / "프롤로그.txt").write_text("시작", encoding="utf-8")
    for number in range(1, 521):
        (book / f"{number}화.txt").write_text("본문", encoding="utf-8")
    with sync_playwright() as playwright:
        browser = getattr(playwright, engine).launch()
        page = browser.new_page(has_touch=width < 600, is_mobile=width < 600)
        enroll_browser(page, origin)
        page.get_by_role("button", name="작품 스캔", exact=True).click()
        expect(page.locator(".shelf-count")).to_have_text("전체 작품 3개")
        page.set_viewport_size({"width": width, "height": 740})
        page.locator(".work").filter(has_text="달빛").click()
        expect(page.locator(".book-summary")).to_be_visible()
        search = page.get_by_role("searchbox")
        search.fill("없는 책")
        results = page.locator(".search-results")
        expect(results).to_have_text("검색 결과가 없습니다.")
        search.fill("새벽")
        expect(results.locator("img")).to_have_attribute("src", re.compile("^data:image"))
        expect(results).to_contain_text("새벽별 · 521화")
        if width < 600:
            results.locator("a").tap()
        else:
            search.press("ArrowDown")
            page.keyboard.press("Enter")
        links = page.locator(".chapter-list a")
        expect(links.first).to_have_text("프롤로그")
        page.get_by_label("회차 번호").fill("500")
        page.get_by_role("button", name="이동", exact=True).click()
        expect(page.locator(".chapter-target")).to_be_in_viewport()
        expect(page.locator(".chapter-target")).to_have_text(re.compile("^500화"))
        expect(page.get_by_label("목록 구간")).to_have_value("500")
        page.get_by_label("회차 정렬").select_option("desc")
        expect(links.first).to_have_text("520화")
        page.get_by_label("목록 구간").select_option("400")
        expect(links.first).to_have_text("120화")
        links.first.click()
        expect(page.locator(".reader-label")).to_have_text("장편 · 120화")
        page.go_back()
        expect(links.first).to_have_text("120화")
        expect(page.get_by_label("회차 정렬")).to_have_value("desc")
        page.get_by_label("회차 번호").fill("521")
        page.get_by_label("회차 번호").press("Enter")
        expect(page.locator("#app-status")).to_have_text("521화를 찾을 수 없습니다.")
        expect(links.first).to_have_text("120화")
        page.get_by_label("회차 번호").fill("500")
        page.get_by_label("회차 번호").press("Enter")
        expect(page.locator(".chapter-target a")).to_have_text("500화")
        expect(page.get_by_label("목록 구간")).to_have_value("0")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()


@pytest.mark.parametrize("engine,width", [("chromium", 1180), ("webkit", 390)])
def test_suggestions_keep_composition_and_caret(server, engine, width):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = getattr(playwright, engine).launch()
        page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=width < 600)
        enroll_browser(page, origin)
        page.locator(".work").filter(has_text="한 줄").click()
        expect(page.locator(".book-summary")).to_be_visible()
        search = page.get_by_role("searchbox")
        results = page.locator(".search-results")
        search.fill("달")
        expect(results).to_contain_text("달빛 도서관")
        box = search.bounding_box()
        pending = []
        page.route(re.compile(r"/api/v1/novels\?q="), lambda route: pending.append(route))
        search.dispatch_event("compositionstart")
        search.evaluate("""input => {
            input.value = '달ㅂ';
            input.dispatchEvent(new InputEvent('input', {bubbles:true, isComposing:true}));
        }""")
        page.wait_for_timeout(350)
        assert not pending
        expect(results).to_be_visible()
        search.evaluate("""input => {
            input.value = '달빛 도서관';
            input.setSelectionRange(2, 2);
        }""")
        with page.expect_request("**/novels?q=*"):
            search.dispatch_event("compositionend")
        expect(results).to_be_visible()
        assert len(pending) == 1
        pending.pop().continue_()
        expect(results).not_to_have_attribute("aria-busy", "true")
        expect(search).to_be_focused()
        assert search.bounding_box() == box
        assert search.evaluate("el => [el.selectionStart, el.selectionEnd]") == [2, 2]
        search.press("Backspace")
        assert results.is_visible()
        search.press("Escape")
        expect(results).to_be_hidden()
        browser.close()


@pytest.mark.parametrize("engine,width", [("chromium", 1180), ("webkit", 390)])
def test_shared_search_clear(server, engine, width):
    origin, _ = server
    with sync_playwright() as playwright:
        browser = getattr(playwright, engine).launch()
        page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=width < 600,
                                has_touch=width < 600)
        enroll_browser(page, origin)
        search = page.get_by_role("searchbox")
        clear = page.get_by_role("button", name="검색어 지우기")
        results = page.locator(".search-results")
        for screen in ("home", "book", "settings"):
            if screen == "book":
                page.locator(".work").filter(has_text="한 줄").click()
                expect(page.locator(".book-summary")).to_be_visible()
            elif screen == "settings":
                page.goto(origin + "/settings")
            expect(clear).to_be_hidden()
            search.fill("달빛")
            expect(clear).to_be_visible()
            expect(results).to_contain_text("달빛 도서관")
            if width < 600:
                clear.tap()
            else:
                clear.click()
            expect(search).to_have_value("")
            expect(search).to_be_focused()
            expect(clear).to_be_hidden()
            expect(results).to_be_hidden()
            if screen == "home":
                expect(page.locator(".work")).to_have_count(2)
                assert "q=" not in page.url
        browser.close()
