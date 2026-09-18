#!/usr/bin/env python3
"""导出 OpenAPI schema 为确定性 JSON（供前端类型生成与 CI 漂移检查）。

用法：
    uv run python scripts/export_openapi.py [输出路径]

默认写到 web/openapi.json；排序键保证多次导出字节一致（CI 可用
git diff --exit-code 检出"后端契约变了但前端类型没重新生成"）。
"""

from __future__ import annotations

import json
import pathlib
import sys


def main() -> int:
    out = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path("web/openapi.json")
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
    from mqt.api.app import app

    schema = app.openapi()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    print(f"OpenAPI 已导出：{out}（{len(schema.get('paths', {}))} 个端点）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
