#!/usr/bin/env python3
"""文档一致性检查：链接、导航登记、绝对路径。

用法（仓库根目录）：
    python scripts/check_docs.py [--repo PATH]

检查项：
1. 相对链接目标必须存在（ERROR）。
2. docs/ 下的文档必须在 docs/README.md 中登记（ERROR）。
3. 禁止把本机绝对路径写成链接（ERROR）。
4. 链接指向未入库目录（.local/ 等）时给出 WARN，不阻断。

退出码：存在 ERROR 返回 1，否则 0。
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from urllib.parse import unquote

SKIP_DIRS = {
    ".git",
    ".venv",
    "node_modules",
    ".local",
    ".tmp",
    ".tmp-rev44",
    ".ruff_cache",
    "_document_work",
    ".review-tmp",
    ".edge-review-tmp",
    "__pycache__",
    "dist",
    "build",
    # 仓库内的对外快照副本：链接按仓库结构书写，不参与链接校验
    "AOCI",
}
UNTRACKED_PREFIXES = (".local/", "_document_work/", "AOCI/团队接入")
LINK_RE = re.compile(r"\]\((?:<([^>]+)>|([^)\s]+))\)")
SCHEME_RE = re.compile(r"^(?:https?:|mailto:|tel:|#)")
ABSOLUTE_RE = re.compile(r"^[A-Za-z]:[/\\]")


def iter_markdown(repo: Path):
    for path in repo.rglob("*.md"):
        rel = path.relative_to(repo)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        yield path, rel


def check_links(repo: Path, path: Path, rel: Path, errors, warnings) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    for lineno, line in enumerate(text.splitlines(), 1):
        for match in LINK_RE.finditer(line):
            target = (match.group(1) or match.group(2) or "").strip()
            if not target or SCHEME_RE.match(target):
                continue
            if ABSOLUTE_RE.match(target):
                errors.append(
                    f"{rel}:{lineno}: 绝对路径不能写成链接（改用纯文本标注本机证据）：{target}"
                )
                continue
            if target.startswith("/"):
                continue
            clean = unquote(target.split("#", 1)[0])
            if not clean:
                continue
            if not (path.parent / clean).exists():
                errors.append(f"{rel}:{lineno}: 链接目标不存在：{target}")
            elif clean.replace("\\", "/").startswith(UNTRACKED_PREFIXES):
                warnings.append(f"{rel}:{lineno}: 链接指向未入库内容：{target}")


def check_nav(repo: Path, errors) -> None:
    nav_path = repo / "docs" / "README.md"
    if not nav_path.is_file():
        errors.append("docs/README.md 不存在，无法校验导航登记")
        return
    nav = nav_path.read_text(encoding="utf-8", errors="replace")
    docs_root = repo / "docs"
    for path in sorted(docs_root.rglob("*.md")):
        if path == nav_path:
            continue
        rel = path.relative_to(repo)
        stem = path.stem
        rel_link = path.relative_to(docs_root).as_posix()
        if stem in nav or rel_link in nav:
            continue
        errors.append(f"{rel}: 未在 docs/README.md 登记（新增文档须同一 PR 内登记）")


def main() -> int:
    parser = argparse.ArgumentParser(description="文档一致性检查")
    parser.add_argument(
        "--repo",
        default=str(Path(__file__).resolve().parent.parent),
        help="仓库根目录，默认取脚本所在目录的父目录",
    )
    args = parser.parse_args()
    repo = Path(args.repo).resolve()

    errors: list[str] = []
    warnings: list[str] = []

    files = list(iter_markdown(repo))
    for path, rel in files:
        check_links(repo, path, rel, errors, warnings)
    check_nav(repo, errors)

    for item in warnings:
        print(f"WARN  {item}")
    for item in errors:
        print(f"ERROR {item}")

    print(
        f"\n检查 {len(files)} 篇 Markdown：{len(errors)} 个错误，{len(warnings)} 个警告。"
    )
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
