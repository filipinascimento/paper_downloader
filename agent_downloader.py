"""Compatibility wrapper for the agent CLI.

Delegates to paper_downloader.agent_cli.main so existing workflows keep working.
"""

from paper_downloader.agent_cli import main

if __name__ == "__main__":
    raise SystemExit(main())
