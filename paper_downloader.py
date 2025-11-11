"""
Headless PDF downloader that can work with direct URLs or DOIs.

Example:
    python paper_downloader.py --doi 10.48550/arXiv.2401.00001
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import urllib.parse
from dataclasses import dataclass
from typing import Callable, Optional

import requests
from bs4 import BeautifulSoup
from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

USER_AGENT = "paper-downloader/1.0 (+https://example.org/)"
DEFAULT_TIMEOUT = 30


class DownloaderError(RuntimeError):
    """Raised when the downloader cannot retrieve a PDF."""


def sanitize_filename(name: str) -> str:
    """Converts arbitrary text into a filesystem-safe filename."""
    cleaned = re.sub(r"[^0-9A-Za-z._-]+", "_", name)
    return (cleaned or "paper").strip("_.")[:200]


def try_find_pdf_link_from_html(html: str, base_url: str) -> Optional[str]:
    """Searches the HTML for anything that looks like a PDF link."""
    soup = BeautifulSoup(html, "html.parser")
    candidates = []

    for tag in soup.find_all("a", href=True):
        href = tag["href"]
        text = (tag.get_text() or "").lower()
        if re.search(r"\.pdf($|\?)", href, re.I) or "pdf" in text:
            candidates.append(href)

    for tag in soup.select("meta, embed, object, iframe"):
        src = tag.get("content") or tag.get("src") or tag.get("data")
        if src and re.search(r"\.pdf($|\?)", src, re.I):
            candidates.append(src)

    for href in candidates:
        joined = urllib.parse.urljoin(base_url, href)
        if joined:
            return joined
    return None


def download_by_requests(pdf_url: str, out_dir: str) -> str:
    """Downloads the PDF via requests (used as a fallback)."""
    os.makedirs(out_dir, exist_ok=True)
    filename = sanitize_filename(urllib.parse.urlparse(pdf_url).path.split("/")[-1] or "paper.pdf")
    path = os.path.join(out_dir, filename)
    with requests.get(pdf_url, stream=True, headers={"User-Agent": USER_AGENT}, timeout=DEFAULT_TIMEOUT) as resp:
        resp.raise_for_status()
        with open(path, "wb") as fh:
            for chunk in resp.iter_content(chunk_size=1 << 14):
                if chunk:
                    fh.write(chunk)
    return path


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

    resp = requests.get(
        doi_url,
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/pdf"},
        timeout=timeout,
        allow_redirects=True,
        stream=True,
    )
    resp.close()
    if resp.status_code >= 400:
        raise DownloaderError(f"DOI resolution failed ({resp.status_code}) for {doi}")
    return resp.url or doi_url


@dataclass
class DownloadResult:
    ok: bool
    path: Optional[str] = None
    method: Optional[str] = None
    pdf_url: Optional[str] = None
    source_url: Optional[str] = None
    error: Optional[str] = None


def download_paper_headless(
    url: str,
    out_dir: str = "papers",
    headful: bool = False,
    max_wait: int = DEFAULT_TIMEOUT,
    login_callback: Optional[Callable] = None,
) -> DownloadResult:
    """
    Tries to download a PDF from the given URL using multiple strategies.
    login_callback can be provided to perform custom site authentication.
    """
    os.makedirs(out_dir, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not headful)
        context = browser.new_context(user_agent=USER_AGENT, accept_downloads=True)
        page = context.new_page()
        try:
            page.goto(url, wait_until="networkidle", timeout=max_wait * 1000)
        except PWTimeout:
            # Keep going with whatever loaded to try other strategies.
            pass

        if login_callback:
            try:
                login_callback(page)
                page.goto(url, wait_until="networkidle", timeout=max_wait * 1000)
            except Exception as exc:
                print(f"login_callback error: {exc}")

        # Strategy A: click an anchor that looks like a PDF link.
        try:
            anchors = page.query_selector_all("a[href]")
            candidate = None
            for anchor in anchors:
                href = anchor.get_attribute("href") or ""
                text = (anchor.inner_text() or "").lower()
                if re.search(r"\.pdf($|\?)", href, re.I) or "pdf" in text:
                    candidate = anchor
                    break

            if candidate:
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

        # Strategy B: intercept PDF responses triggered by clicking heuristics.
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
                    or re.search(r"\.pdf($|\?)", href, re.I)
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
            filename = sanitize_filename(urllib.parse.urlparse(pdf_url_detected).path.split("/")[-1] or "paper.pdf")
            out_path = os.path.join(out_dir, filename)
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

        # Strategy C: parse DOM and fallback to direct HTTP download.
        html = page.content()
        browser.close()
        possible_pdf = try_find_pdf_link_from_html(html, page.url or url)
        if possible_pdf:
            try:
                out_path = download_by_requests(possible_pdf, out_dir)
                return DownloadResult(ok=True, path=out_path, method="requests", pdf_url=possible_pdf, source_url=url)
            except Exception as exc:
                return DownloadResult(ok=False, error=f"requests fallback failed: {exc}", source_url=url)

        return DownloadResult(ok=False, error="No PDF found.", source_url=url)


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Download papers by URL or DOI using Playwright.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--url", help="Direct page URL containing or linking to the PDF.")
    group.add_argument("--doi", help="DOI, DOI URL, or plain DOI string.")
    parser.add_argument("--out-dir", default="papers", help="Directory to store downloaded PDFs.")
    parser.add_argument("--headful", action="store_true", help="Run browser in headful mode for debugging.")
    parser.add_argument("--max-wait", type=int, default=DEFAULT_TIMEOUT, help="Seconds to wait for each network step.")
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    target_url = args.url
    if args.doi:
        try:
            target_url = resolve_doi(args.doi)
            print(f"Resolved DOI to {target_url}")
        except DownloaderError as exc:
            print(f"Failed to resolve DOI: {exc}", file=sys.stderr)
            return 2
    assert target_url
    result = download_paper_headless(
        target_url,
        out_dir=args.out_dir,
        headful=args.headful,
        max_wait=args.max_wait,
    )
    if result.ok:
        print(f"Downloaded PDF to {result.path} (method={result.method})")
        if result.pdf_url:
            print(f"PDF URL: {result.pdf_url}")
        return 0
    print(f"Download failed: {result.error or 'unknown error'}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
