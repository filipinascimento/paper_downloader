"""
OpenAI agent wrapper that uses download_paper_headless as a callable tool.

Example:
    python agent_downloader.py --doi 10.48550/arXiv.2401.00001
"""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import asdict
from typing import Dict, List

from openai import OpenAI

from paper_downloader import (
    DEFAULT_TIMEOUT,
    DownloaderError,
    download_paper_headless,
    resolve_doi,
)

MODEL_DEFAULT = os.environ.get("OPENAI_AGENT_MODEL", "gpt-5-nano")
MAX_AGENT_TURNS = 4


def build_tool_spec() -> List[dict]:
    """Describe the download tool for the Responses API."""
    parameters = {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "Landing page URL that links to the PDF."},
            "doi": {"type": "string", "description": "Optional DOI to resolve when URL is unknown."},
            "out_dir": {"type": "string", "description": "Directory to store the PDF."},
            "headful": {"type": "boolean", "description": "Run the browser with a visible window."},
            "max_wait": {
                "type": "integer",
                "description": "Seconds to wait for navigation/download events.",
            },
        },
        "required": [],
    }
    return [
        {
            "type": "function",
            "name": "download_paper",
            "description": "Open the URL with a headless browser and download the PDF if available.",
            "parameters": parameters,
        }
    ]


def handle_download_tool(arguments: Dict) -> Dict:
    """Runs the local download helper according to the tool arguments."""
    url = (arguments.get("url") or "").strip()
    doi = (arguments.get("doi") or "").strip()
    out_dir = (arguments.get("out_dir") or "papers").strip() or "papers"
    headful = bool(arguments.get("headful", False))
    max_wait = int(arguments.get("max_wait") or DEFAULT_TIMEOUT)

    if not url and doi:
        try:
            url = resolve_doi(doi, timeout=max_wait)
        except DownloaderError as exc:
            return {"ok": False, "error": f"DOI resolution failed: {exc}", "source_doi": doi}

    if not url:
        return {"ok": False, "error": "Tool requires either a URL or DOI."}

    result = download_paper_headless(
        url=url,
        out_dir=out_dir,
        headful=headful,
        max_wait=max_wait,
    )
    payload = asdict(result)
    payload["out_dir"] = out_dir
    return payload


def build_initial_prompt(url: str | None, doi: str | None, out_dir: str) -> str:
    """Creates the instruction message for the agent."""
    if url:
        return (
            f"Download the research PDF reachable from this page:\n"
            f"{url}\n"
            f"Save it under the directory '{out_dir}' and let me know where it ended up."
        )
    assert doi
    return (
        "Resolve the following DOI, fetch the associated PDF, and save it locally.\n"
        f"DOI: {doi}\n"
        f"Store the file inside '{out_dir}'. If downloading fails, explain the next steps."
    )


def run_agent(prompt: str, model: str, tools: List[dict], max_turns: int) -> str:
    """Executes the Reponses API loop until the model finishes or max_turns exhausted."""
    client = OpenAI()
    conversation: List[dict] = [
        {"type": "message", "role": "user", "content": prompt},
    ]

    for turn in range(max_turns):
        response = client.responses.create(model=model, input=conversation, tools=tools)

        output_items = getattr(response, "output", []) or []

        # Handle any function tool calls.
        tool_calls = [item for item in output_items if getattr(item, "type", None) == "function_call"]
        if tool_calls:
            for tool_call in tool_calls:
                call_id = getattr(tool_call, "call_id", None) or getattr(tool_call, "id", None) or "call_0"
                tool_name = getattr(tool_call, "name", "")
                try:
                    args = json.loads(getattr(tool_call, "arguments", "") or "{}")
                except json.JSONDecodeError:
                    args = {}
                if tool_name != "download_paper":
                    result = {"ok": False, "error": f"Unknown tool '{tool_name}'."}
                else:
                    result = handle_download_tool(args)
                conversation.append(
                    {
                        "type": "function_call_output",
                        "call_id": call_id,
                        "output": json.dumps(result),
                    }
                )
            continue

        # Fallback: collect any textual items from the response object.
        texts = []
        for item in output_items:
            if getattr(item, "type", None) == "message":
                for content in getattr(item, "content", []) or []:
                    if getattr(content, "type", None) == "output_text":
                        texts.append(getattr(content, "text", ""))
        if texts:
            final_text = "\n".join(texts).strip()
            if final_text:
                return final_text

        conversation.append(
            {
                "type": "message",
                "role": "assistant",
                "content": "I still need more info to proceed.",
            }
        )

    return "Agent stopped after reaching the maximum number of turns without a final answer."


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Agent-based PDF downloader that calls the local Playwright tool.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--url", help="Landing page URL to download from.")
    group.add_argument("--doi", help="DOI to resolve and download.")
    parser.add_argument("--out-dir", default="papers", help="Destination directory for PDFs.")
    parser.add_argument("--model", default=MODEL_DEFAULT, help="OpenAI model to use (default: gpt-5.1-nano).")
    parser.add_argument("--max-turns", type=int, default=MAX_AGENT_TURNS, help="Max agent-tool loop iterations.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    prompt = build_initial_prompt(args.url, args.doi, args.out_dir)
    tools = build_tool_spec()
    summary = run_agent(prompt, args.model, tools, args.max_turns)
    print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
