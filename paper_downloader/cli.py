"""Command line interface for the paper_downloader package."""

from __future__ import annotations

import argparse
import sys
from typing import Optional

from .downloader import DEFAULT_TIMEOUT, DownloaderError, download_paper


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Download papers by URL or DOI.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--url", help="Direct page URL containing or linking to the PDF.")
    group.add_argument("--doi", help="DOI, DOI URL, or plain DOI string.")
    parser.add_argument("--out-dir", default="papers", help="Directory to store downloaded PDFs.")
    parser.add_argument("--headful", action="store_true", help="Run browser in headful mode for debugging.")
    parser.add_argument(
        "--max-wait",
        type=int,
        default=DEFAULT_TIMEOUT,
        help="Seconds to wait for each network step (also used for DOI resolution).",
    )
    parser.add_argument(
        "--skip-simple",
        action="store_true",
        help="Skip the fast heuristics and jump straight to the browser fallback.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    try:
        result = download_paper(
            url=args.url,
            doi=args.doi,
            out_dir=args.out_dir,
            headful=args.headful,
            max_wait=args.max_wait,
            use_simple_heuristics=not args.skip_simple,
        )
    except DownloaderError as exc:
        print(f"Failed to resolve DOI: {exc}", file=sys.stderr)
        return 2

    if result.ok:
        print(f"Downloaded PDF to {result.path} (method={result.method})")
        if result.pdf_url:
            print(f"PDF URL: {result.pdf_url}")
        return 0

    print(f"Download failed: {result.error or 'unknown error'}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
