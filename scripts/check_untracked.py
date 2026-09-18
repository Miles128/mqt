#!/usr/bin/env python3
"""守卫：src/ 与 tests/ 下不应存在未跟踪的 .py 文件。

背景：曾因 .gitignore 写成未锚定的 `data/`，导致 src/mqt/data/ 与
tests/data/ 下新增模块被静默忽略、从未入库（CI 看不到、本地却能跑）。
本脚本在提交前拦截这类"本地存在但未入库"的文件。
"""

from __future__ import annotations

import subprocess


def main() -> int:
    out = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard", "--", "src", "tests"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    if not out:
        return 0
    files = [f for f in out.splitlines() if f.endswith(".py")]
    if not files:
        return 0
    print("发现 src/ 或 tests/ 下未跟踪的 Python 文件（可能被 .gitignore 误忽略）：")
    for f in files:
        print(f"  {f}")
    print("\n处理：git add 纳入版本控制，或修正 .gitignore（注意锚定，如 /data/）。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
