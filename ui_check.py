# Optional smoke test. Install playwright and Chromium separately.
import os
import tempfile
import time

from playwright.sync_api import sync_playwright

from test_server import test_server

with tempfile.TemporaryDirectory() as folder, sync_playwright() as pw:
    with test_server(DB=folder + "/ui.db", ADMIN_KEY="test", DEMO="1", EVAL_HOOKS="0"):
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM"))
        page = browser.new_page()
        page.set_default_timeout(12000)
        page.on("pageerror", lambda e: print(e, flush=True))
        for _ in range(150):
            try:
                if page.goto("http://127.0.0.1:8080/").ok:
                    break
            except Exception:
                pass
            time.sleep(0.2)
        assert (
            page.request.get("http://127.0.0.1:8080/api/eval/providers").status == 401
        )
        page.fill("#secret", "test")

        def click(s):
            page.get_by_role("button", name=s, exact=True).click()

        click("Connect")
        page.locator("#stats article").first.wait_for()
        click("Teams & keys")
        click("Create team")
        page.locator("#configs td").first.wait_for()
        click("Chat")
        assert page.input_value("#teamKey").startswith("tm_")
        assert "tm_" not in page.inner_text("#note")

        def ask(q):
            page.fill("#question", q)
            page.press("#question", "Enter")
            page.wait_for_function("!document.querySelector('#sendChat').disabled")
            assert not page.inner_text("#chatError"), page.inner_text("#chatError")

            return page.locator(".turn").last.inner_text()

        assert "Gemini" in ask("Delivery fee?")
        click("New chat")
        assert "Cache HIT" in ask("Shipping price?")
        click("Groq")
        page.check("#streamChat")
        reply = ask("Hello Groq")
        assert "Groq" in reply and "Hello Groq" in reply and "16 tokens" in reply, reply
        click("Gemini")
        assert "Gemini" in ask("Hello Gemini")
        page.uncheck("#streamChat")
        assert "Fallback" in ask("429")
        click("Refund Agent")
        for num, state in [
            ("101", "refunded"),
            ("102", "expired"),
            ("101", "refunded"),
        ]:
            page.select_option("#order", num)
            click("Run refund agent")
            page.wait_for_function("!document.querySelector('#sendRefund').disabled")
            assert state in page.locator(".turn").last.inner_text(), page.inner_text(
                "#chatError"
            )
            assert page.locator(".turn").last.locator("details small").count() >= 2
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.fill("#teamKey", "tm_invalid")
        assert page.locator(".turn").count() == 0
        click("Run refund agent")
        page.get_by_text("HTTP 401", exact=False).wait_for()
        print(
            "Chat modes, cache, SSE, fallback, mock refund, traces, narrow layout and invalid key passed"
        )
        page.set_viewport_size({"width": 1280, "height": 900})
        click("Prompts & evaluations")
        click("Save new version")
        page.locator("#registry td").first.wait_for()
        page.fill("[name=body]", "Label {{case}}")
        click("Save new version")
        page.locator("#registry tr").nth(2).wait_for()
        click("Compare on both models")
        page.locator("#jobs td").first.wait_for(timeout=12000)
        print("Dashboard, team, prompts, eval and disabled hooks passed")
        click("Teams & keys")
        click("Edit")
        assert page.input_value("#teams [name=team]") == "1"
        page.fill("[name=shadow_pct]", "100")
        click("Save settings")
        page.wait_for_function(
            """document.querySelector("#configs tr:nth-child(2) td:nth-child(6)").textContent==="100" """
        )
        click("Chat")
        page.select_option("#chatTeam", "1")
        click("Auto")
        click("New chat")
        assert "Gemini" in ask("**Test** shadow reply")
        assert page.locator(".turn .bold").last.inner_text() == "Test"
        click("Shadow traffic")
        page.locator("#shadowReport td").first.wait_for(timeout=18000)
        click("Cache & guardrails")
        page.locator("#cacheReport td").first.wait_for()
        print("Team selection, rich text, shadow report and cache analytics passed")
        browser.close()
