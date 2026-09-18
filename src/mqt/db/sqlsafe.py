"""SQL 拼接护栏：把"受控但无校验"的 f-string SQL 收敛成显式校验。

背景：项目里有少量必须动态拼接的 SQL（列清单、数据源 FROM 片段），输入虽来自
常量/自身代码，但缺乏护栏——一旦将来有人把用户输入接进来就是注入面。
本模块提供最小校验原语，命名直白（ident/literal/read_source）。
"""

from __future__ import annotations

import re

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# 只允许 read_parquet('...') / sqlite_scan('...', '...') 两种受控数据源
_READ_SOURCE = re.compile(r"^(?:read_parquet|sqlite_scan)\('[^']*'(?:,\s*'[^']*')?\)$")


def ident(name: str) -> str:
    """校验标识符（表名/列名），非法即抛 ValueError。"""
    if not _IDENT.match(name or ""):
        raise ValueError(f"非法 SQL 标识符: {name!r}")
    return name


def idents(names: list[str]) -> str:
    """校验并拼接列清单（逗号分隔）。"""
    return ", ".join(ident(n) for n in names)


def literal(value: str) -> str:
    """SQL 字符串字面量（单引号转义），用于路径等。"""
    if "\x00" in value:
        raise ValueError("SQL 字面量含空字节")
    return "'" + value.replace("'", "''") + "'"


def read_source(fragment: str) -> str:
    """校验 FROM 片段只能是受控读取源（read_parquet/sqlite_scan）。"""
    if not _READ_SOURCE.match(fragment or ""):
        raise ValueError(f"非法数据源片段: {fragment!r}")
    return fragment
