# Paper Downloader

Package that exposes both a CLI and Python API for downloading research PDFs.  
It first tries lightweight HTML heuristics (links, buttons, embeds) before falling back to Playwright browser automation, keeping most downloads fast.

## Installation

1. (Optional) Activate your preferred environment, e.g. `conda activate paper_downloader`.
2. Install the project in editable mode (includes the optional agent extra):

    ```bash
    pip install -r requirements.txt
    python -m playwright install
    ```

   You can also install directly via `pip install .` (add `.[agent]` if you want the OpenAI helper).

## Usage

Download by DOI (plain string, DOI URL, or prefixed with `doi:`):

```bash
paper-downloader --doi 10.48550/arXiv.2401.00001
```

Download from a direct URL:

```bash
paper-downloader --url https://arxiv.org/abs/2401.00001 --out-dir papers
```

Flags of interest:

- `--headful` – watch what the browser does while debugging.
- `--max-wait` – tune per-site latency (seconds).
- `--out-dir` – choose where the PDFs land (created automatically).
- `--skip-simple` – jump straight to the Playwright fallback if you do not want the fast heuristics.

The CLI reports the strategy used (`simple-direct`, `simple-heuristic`, `playwright-click`, `playwright-response`, or `requests`) and the resolved PDF URL when available.

Set `PAPER_DOWNLOADER_UA` if you need to masquerade as a specific browser user agent (defaults to a modern Chrome string).

## Library usage

```python
from paper_downloader import download_paper

result = download_paper(url="https://arxiv.org/abs/2401.00001")
if result.ok:
    print("Saved to", result.path)
else:
    print("Download failed:", result.error)
```

The API accepts either a `url` or `doi`, exposes `use_simple_heuristics`, and still allows advanced consumers to provide a custom `login_callback`.

## Agent mode (OpenAI)

When you need an LLM to coordinate multiple download attempts or reason about alternative URLs, use the agent wrapper. Install the optional dependency set first (`pip install .[agent]` or use the provided requirements file), then run the CLI:

```bash
export OPENAI_API_KEY=sk-...
paper-agent-downloader --doi 10.48550/arXiv.2401.00001
```

The agent automatically calls the local tool, feeds success/failure details back to the model, and will iterate up to `--max-turns` times. Use `--url` for direct links, `--out-dir` to change the destination folder, and `--model` if you want to override the default.

> Tip: `python -m paper_downloader ...` and `python agent_downloader.py ...` continue to work if you prefer direct module execution.
