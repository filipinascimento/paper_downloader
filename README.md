# Paper Downloader

Headless Playwright helper that fetches research PDFs starting from a page URL or a DOI.  
Useful for automating "open page → find PDF → download" flows that need a real browser.

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install
```

## Usage

Download by DOI (plain string, DOI URL, or prefixed with `doi:`):

```bash
python paper_downloader.py --doi 10.48550/arXiv.2401.00001
```

Download from a direct URL:

```bash
python paper_downloader.py --url https://arxiv.org/abs/2401.00001 --out-dir papers
```

Flags of interest:

- `--headful` – watch what the browser does while debugging.
- `--max-wait` – tune per-site latency (seconds).
- `--out-dir` – choose where the PDFs land (created automatically).

The script reports the strategy used (`playwright-click`, `playwright-response`, or `requests`) and the resolved PDF URL when available. Provide a `login_callback` when importing `download_paper_headless` from another module if a site needs authentication before the PDF link appears.

## Agent mode (OpenAI)

When you need an LLM to coordinate multiple download attempts or reason about alternative URLs, use the agent wrapper. It exposes the downloader as a tool through the OpenAI Responses API (defaults to `gpt-5.1-nano` and reads `OPENAI_API_KEY`):

```bash
export OPENAI_API_KEY=sk-...
python agent_downloader.py --doi 10.48550/arXiv.2401.00001
```

The agent automatically calls the local tool, feeds success/failure details back to the model, and will iterate up to `--max-turns` times. Use `--url` for direct links, `--out-dir` to change the destination folder, and `--model` if you want to override the default.
