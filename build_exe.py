"""Build the standalone Windows application (KuCoinTradeBot.exe).

Usage:
    python build_exe.py

This is a thin wrapper around PyInstaller using tradebot.spec. The resulting
app lands in dist/KuCoinTradeBot/. Distribute that whole folder; users run
KuCoinTradeBot.exe inside it.
"""
from __future__ import annotations

import subprocess
import sys


def main() -> int:
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "tradebot.spec"]
    print("Running:", " ".join(cmd))
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
