"""Common interface of the site adapters."""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from datetime import date

from playwright.sync_api import Page, Response, TimeoutError as PlaywrightTimeout

from ..models import FareObservation, SearchFailed

CAPTCHA_URL = re.compile(r"/sorry/|captcha", re.I)
CAPTCHA_TEXT = re.compile(
    r"are you a person or a robot|unusual traffic|tr\u00e1fego incomum|n\u00e3o sou um rob\u00f4|confirme que voc\u00ea \u00e9 humano"
    r"|press (and|&) hold|verify you are human", re.I)
REJECT_COOKIES = re.compile(r"^(rejeitar|recusar)( tudo| todos)?$|^(aceitar )?(apenas|somente) (os |o )?(necess\u00e1rios?|essencia(l|is))$", re.I)


def page_problem(url: str, status: int | None, text: str) -> tuple[str, str] | None:
    """(outcome, detail) when the site refused to serve the page, else None."""
    if CAPTCHA_URL.search(url) or CAPTCHA_TEXT.search(text):
        return "captcha", f"CAPTCHA page at {url.split('?')[0]}"
    if status == 404:
        return "empty", "HTTP 404: the site has no page for this route"
    if status is not None and status >= 400:
        return "blocked", f"HTTP {status}"
    return None


class Site(ABC):
    name: str

    def __init__(self, page: Page, timeout_ms: int):
        self.page = page
        self.timeout_ms = timeout_ms
        self.url = ""
        self.http_status: int | None = None

    @abstractmethod
    def search(self, origin: str, destination: str, month: date) -> list[FareObservation]:
        """Fares for departures in that month. Raises SearchFailed when there are none."""

    def open(self, url: str) -> Response | None:
        self.url, self.http_status = url, None
        try:
            response = self.page.goto(url, wait_until="domcontentloaded", timeout=self.timeout_ms)
        except PlaywrightTimeout:
            raise SearchFailed("blocked", f"page did not load in {self.timeout_ms // 1000} s") from None
        self.http_status = response.status if response else None
        self.check()
        self.reject_cookies()
        return response

    def check(self) -> None:
        """Never tries to get past a CAPTCHA or a block: it only reports it."""
        problem = page_problem(self.page.url, self.http_status, self.page.locator("body").inner_text())
        if problem:
            raise SearchFailed(*problem)

    def reject_cookies(self) -> None:
        button = self.page.get_by_role("button", name=REJECT_COOKIES)
        if button.count():
            button.first.click(timeout=5000)
