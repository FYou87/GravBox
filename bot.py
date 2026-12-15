#!/usr/bin/env python3
"""
GravBox — Multi-User Sandboxed Agent Gateway for Feishu/Lark.

Thin entrypoint kept at repository root for seamless compatibility with
`python bot.py` and existing systemd unit configurations. All core logic
lives in the `gravbox` package.
"""

from gravbox.app import main


if __name__ == "__main__":
    main()
