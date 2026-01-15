"""paper_downloader package exports."""

__all__ = [
    "__version__",
    "DEFAULT_TIMEOUT",
    "DownloadResult",
    "DownloaderError",
    "download_paper",
    "download_paper_headless",
    "download_with_browser",
    "download_with_simple_heuristics",
    "download_by_requests",
    "resolve_doi",
]

from .downloader import (
    DEFAULT_TIMEOUT,
    DownloadResult,
    DownloaderError,
    download_by_requests,
    download_paper,
    download_paper_headless,
    download_with_browser,
    download_with_simple_heuristics,
    resolve_doi,
)

__version__ = "0.1.0"
