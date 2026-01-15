"""Core download helpers and public API for the paper_downloader package."""

from __future__ import annotations

import os
import re
import urllib.parse
from dataclasses import dataclass
from typing import Callable, Optional

import requests
from bs4 import BeautifulSoup
from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

USER_AGENT = os.environ.get(
    "PAPER_DOWNLOADER_UA",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
)
DEFAULT_TIMEOUT = 30


class DownloaderError(RuntimeError):
    """Raised when the downloader cannot retrieve a PDF."""


@dataclass
class DownloadResult:
    ok: bool
    path: Optional[str] = None
    method: Optional[str] = None
    pdf_url: Optional[str] = None
    source_url: Optional[str] = None
    error: Optional[str] = None


def sanitize_filename(name: str) -> str:
    """Converts arbitrary text into a filesystem-safe filename."""
    cleaned = re.sub(r"[^0-9A-Za-z._-]+", "_", name)
    return (cleaned or "paper").strip("_.")[:200]


def _ensure_output_path(out_dir: str, filename: str) -> str:
    os.makedirs(out_dir, exist_ok=True)
    return os.path.join(out_dir, sanitize_filename(filename or "paper.pdf"))


def _save_response_content(resp: requests.Response, out_dir: str, fallback_name: str) -> str:
    filename = sanitize_filename(resp.headers.get("Content-Disposition", fallback_name) or fallback_name)
    path = _ensure_output_path(out_dir, filename)
    with open(path, "wb") as fh:
        for chunk in resp.iter_content(chunk_size=1 << 14):
            if chunk:
                fh.write(chunk)
    return path


def download_by_requests(pdf_url: str, out_dir: str, timeout: int = DEFAULT_TIMEOUT) -> str:
    """Simple helper that downloads the PDF via requests."""
    with requests.get(pdf_url, stream=True, headers={"User-Agent": USER_AGENT}, timeout=timeout) as response:
        response.raise_for_status()
        filename = urllib.parse.urlparse(pdf_url).path.split("/")[-1] or "paper.pdf"
        return _save_response_content(response, out_dir, filename)


def resolve_doi(doi: str, timeout: int = DEFAULT_TIMEOUT) -> str:
    """Resolves a DOI or DOI-style URL into the final landing page URL."""
    doi = doi.strip()
    if not doi:
        raise DownloaderError("DOI is empty.")

    if doi.lower().startswith(("http://", "https://")):
        return doi

    if doi.lower().startswith("doi:"):
        doi = doi[4:]

    encoded = urllib.parse.quote(doi, safe="/")
    doi_url = f"https://doi.org/{encoded}"

    resp: Optional[requests.Response] = None
    try:
        resp = requests.get(
            doi_url,
            headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/pdf"},
            timeout=timeout,
            allow_redirects=True,
            stream=True,
        )
        resp.raise_for_status()
        resolved = resp.url or doi_url
        resp.close()
        return resolved
    except Exception as exc:
        if resp is not None:
            resp.close()
        # Try again with a headless browser to mimic a real user visit.
        try:
            return _resolve_doi_via_browser(doi_url, timeout)
        except Exception:
            raise DownloaderError(f"DOI resolution failed ({exc}) for {doi}") from exc


def _resolve_doi_via_browser(doi_url: str, timeout: int) -> str:
    """Fallback DOI resolver that loads the DOI inside Playwright."""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(user_agent=USER_AGENT)
        page = context.new_page()
        try:
            page.goto(doi_url, wait_until="domcontentloaded", timeout=timeout * 1000)
            final_url = page.url or doi_url
        finally:
            browser.close()
    return final_url


def _looks_like_pdf_url(url: str) -> bool:
    return bool(re.search(r"\.pdf($|\?)", url, re.I))


def _candidate_from_onclick(value: str | None) -> Optional[str]:
    if not value:
        return None
    match = re.search(r"(https?://[^\s'\";]+\.pdf)", value, re.I)
    if match:
        return match.group(1)
    return None


def try_find_pdf_link_from_html(html: str, base_url: str) -> Optional[str]:
    """Searches the HTML for buttons/anchors/iframes that look like PDF links."""
    soup = BeautifulSoup(html, "html.parser")
    candidates = []

    # Anchors and buttons with obvious cues.
    for tag in soup.find_all(["a", "button"], href=True):
        href = tag.get("href") or ""
        text = (tag.get_text() or "").lower()
        if _looks_like_pdf_url(href) or "pdf" in text or "download" in text:
            candidates.append(href)

    for tag in soup.find_all("button"):
        onclick = tag.get("onclick")
        inferred = _candidate_from_onclick(onclick)
        if inferred:
            candidates.append(inferred)

    for tag in soup.select("meta, embed, object, iframe"):
        src = tag.get("content") or tag.get("src") or tag.get("data")
        if src and _looks_like_pdf_url(src):
            candidates.append(src)

    for href in candidates:
        joined = urllib.parse.urljoin(base_url, href)
        if joined:
            return joined
    return None


def _download_pdf_via_api(playwright, context, pdf_url: str, out_dir: str, timeout: int) -> Optional[str]:
    """Uses Playwright's request context (with existing cookies) to grab a PDF directly."""
    api_context = playwright.request.new_context(
        storage_state=context.storage_state(),
        user_agent=USER_AGENT,
    )
    try:
        response = api_context.get(pdf_url, timeout=timeout * 1000)
        if not response.ok:
            return None
        content_type = (response.headers or {}).get("content-type", "").lower()
        if "application/pdf" not in content_type and not _looks_like_pdf_url(pdf_url):
            return None
        filename = urllib.parse.urlparse(pdf_url).path.split("/")[-1] or "paper.pdf"
        out_path = os.path.join(out_dir, sanitize_filename(filename))
        with open(out_path, "wb") as fh:
            fh.write(response.body())
        return out_path
    except Exception:
        return None
    finally:
        try:
            api_context.dispose()
        except Exception:
            pass


def download_with_simple_heuristics(url: str, out_dir: str, timeout: int = DEFAULT_TIMEOUT) -> DownloadResult:
    """
    Fast path that fetches the page with requests and inspects static HTML for PDF links.
    Returns a successful DownloadResult if a PDF is found, otherwise ok=False.
    """
    headers = {"User-Agent": USER_AGENT, "Accept": "text/html,application/pdf"}
    resp: Optional[requests.Response] = None
    try:
        resp = requests.get(url, headers=headers, timeout=timeout, allow_redirects=True, stream=True)
        resp.raise_for_status()
    except Exception as exc:
        return DownloadResult(ok=False, error=f"Heuristic fetch failed: {exc}", source_url=url)

    try:
        final_url = resp.url or url
        content_type = resp.headers.get("content-type", "").lower()
        if "application/pdf" in content_type or _looks_like_pdf_url(final_url):
            filename = urllib.parse.urlparse(final_url).path.split("/")[-1] or "paper.pdf"
            try:
                path = _save_response_content(resp, out_dir, filename)
                return DownloadResult(
                    ok=True, path=path, method="simple-direct", pdf_url=final_url, source_url=final_url
                )
            except Exception as exc:
                return DownloadResult(ok=False, error=f"Saving direct PDF failed: {exc}", source_url=final_url)

        try:
            html = resp.text
        except Exception as exc:
            return DownloadResult(ok=False, error=f"Failed to parse HTML: {exc}", source_url=final_url)

        possible_pdf = try_find_pdf_link_from_html(html, final_url)
        if possible_pdf:
            try:
                path = download_by_requests(possible_pdf, out_dir, timeout=timeout)
                return DownloadResult(
                    ok=True,
                    path=path,
                    method="simple-heuristic",
                    pdf_url=possible_pdf,
                    source_url=final_url,
                )
            except Exception as exc:
                return DownloadResult(ok=False, error=f"Heuristic PDF download failed: {exc}", source_url=final_url)

        return DownloadResult(ok=False, error="No obvious PDF link detected heuristically.", source_url=final_url)
    finally:
        if resp is not None:
            resp.close()


def download_with_browser(
    url: str,
    out_dir: str = "papers",
    headful: bool = False,
    max_wait: int = DEFAULT_TIMEOUT,
    login_callback: Optional[Callable] = None,
) -> DownloadResult:
    """
    Opens the URL in Playwright, clicks on likely download buttons, and intercepts PDF responses.
    """
    os.makedirs(out_dir, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not headful)
        context = browser.new_context(user_agent=USER_AGENT, accept_downloads=True)
        page = context.new_page()
        try:
            page.goto(url, wait_until="networkidle", timeout=max_wait * 1000)
        except PWTimeout:
            pass
        except Exception as exc:
            try:
                browser.close()
            except Exception:
                pass
            return DownloadResult(ok=False, error=f"Browser navigation failed: {exc}", source_url=url)

        if login_callback:
            try:
                login_callback(page)
                page.goto(url, wait_until="networkidle", timeout=max_wait * 1000)
            except Exception as exc:
                print(f"login_callback error: {exc}")

        # Strategy A: grab an anchor that looks like a PDF link (direct request first, click second).
        try:
            anchors = page.query_selector_all("a[href]")
            candidate = None
            candidate_href: Optional[str] = None
            for anchor in anchors:
                href = anchor.get_attribute("href") or ""
                text = (anchor.inner_text() or "").lower()
                if _looks_like_pdf_url(href) or "pdf" in text:
                    candidate = anchor
                    candidate_href = href
                    break

            if candidate:
                if candidate_href:
                    pdf_url_direct = urllib.parse.urljoin(page.url or url, candidate_href)
                    out_path = _download_pdf_via_api(
                        p, context, pdf_url_direct, out_dir, timeout=max_wait
                    )
                    if out_path:
                        browser.close()
                        return DownloadResult(
                            ok=True,
                            path=out_path,
                            method="playwright-request",
                            pdf_url=pdf_url_direct,
                            source_url=url,
                        )
                with page.expect_download(timeout=max_wait * 1000) as download_info:
                    candidate.click()
                download = download_info.value
                filename = sanitize_filename(download.suggested_filename or "paper.pdf")
                out_path = os.path.join(out_dir, filename)
                download.save_as(out_path)
                browser.close()
                return DownloadResult(ok=True, path=out_path, method="playwright-click", source_url=url)
        except PWTimeout:
            pass
        except Exception as exc:
            print(f"Strategy A failed: {exc}")

        # Strategy B: intercept PDF responses triggered by broad clicks.
        pdf_body: Optional[bytes] = None
        pdf_url_detected: Optional[str] = None

        def _response_handler(response):
            nonlocal pdf_body, pdf_url_detected
            try:
                content_type = response.headers.get("content-type", "")
                if "application/pdf" in content_type.lower():
                    pdf_url_detected = response.url
                    if pdf_body is None:
                        pdf_body = response.body()
            except Exception:
                pass

        context.on("response", _response_handler)

        try:
            candidates = page.query_selector_all("a, button, input[type=button], input[type=submit]")
            for element in candidates:
                label = (element.inner_text() or "").strip().lower()
                href = element.get_attribute("href") or ""
                looks_like_pdf = (
                    "pdf" in label
                    or "download" in label
                    or "full text" in label
                    or _looks_like_pdf_url(href)
                )
                if not looks_like_pdf:
                    continue
                try:
                    with page.expect_response(
                        lambda resp: "application/pdf" in (resp.headers.get("content-type") or "").lower(),
                        timeout=max_wait * 1000,
                    ) as response_ctx:
                        element.click()
                    response = response_ctx.value
                    pdf_url_detected = response.url
                    pdf_body = response.body()
                    break
                except PWTimeout:
                    continue
                except Exception:
                    continue
        except Exception as exc:
            print(f"Strategy B click error: {exc}")

        if pdf_body and pdf_url_detected:
            filename = urllib.parse.urlparse(pdf_url_detected).path.split("/")[-1] or "paper.pdf"
            out_path = os.path.join(out_dir, sanitize_filename(filename))
            with open(out_path, "wb") as fh:
                fh.write(pdf_body)
            browser.close()
            return DownloadResult(
                ok=True,
                path=out_path,
                method="playwright-response",
                pdf_url=pdf_url_detected,
                source_url=url,
            )

        # Strategy C: parse DOM and use the API context to fetch the PDF.
        html = page.content()
        current_url = page.url or url
        possible_pdf = try_find_pdf_link_from_html(html, current_url)
        if possible_pdf:
            out_path = _download_pdf_via_api(p, context, possible_pdf, out_dir, timeout=max_wait)
            if out_path:
                browser.close()
                return DownloadResult(
                    ok=True,
                    path=out_path,
                    method="playwright-request",
                    pdf_url=possible_pdf,
                    source_url=current_url,
                )
            try:
                out_path = download_by_requests(possible_pdf, out_dir, timeout=max_wait)
                browser.close()
                return DownloadResult(
                    ok=True,
                    path=out_path,
                    method="requests",
                    pdf_url=possible_pdf,
                    source_url=current_url,
                )
            except Exception as exc:
                browser.close()
                return DownloadResult(ok=False, error=f"requests fallback failed: {exc}", source_url=current_url)

        browser.close()
        return DownloadResult(ok=False, error="No PDF found via browser automation.", source_url=current_url)


def download_paper(
    url: str | None = None,
    doi: str | None = None,
    out_dir: str = "papers",
    headful: bool = False,
    max_wait: int = DEFAULT_TIMEOUT,
    login_callback: Optional[Callable] = None,
    use_simple_heuristics: bool = True,
) -> DownloadResult:
    """
    Public API used by both the CLI and external callers.
    It resolves the DOI if needed, tries fast heuristics first, and then falls back to the browser workflow.
    """
    if not url and not doi:
        raise DownloaderError("Either url or doi must be provided.")

    target_url = url
    if not target_url and doi:
        target_url = resolve_doi(doi, timeout=max_wait)

    assert target_url
    simple_result: Optional[DownloadResult] = None
    if use_simple_heuristics:
        simple_result = download_with_simple_heuristics(target_url, out_dir=out_dir, timeout=max_wait)
        if simple_result.ok:
            return simple_result

    browser_result = download_with_browser(
        url=target_url,
        out_dir=out_dir,
        headful=headful,
        max_wait=max_wait,
        login_callback=login_callback,
    )
    if browser_result.ok or simple_result is None:
        return browser_result

    # Include the heuristic failure reason for easier debugging.
    combined_error = (
        f"Heuristics failed ({simple_result.error or 'unknown'}) "
        f"and browser fallback failed ({browser_result.error or 'unknown'})."
    )
    return DownloadResult(ok=False, error=combined_error, source_url=browser_result.source_url or simple_result.source_url)


# Backwards compatibility name.
download_paper_headless = download_with_browser
