"""便携版资源定位：优先从 exe/脚本同目录的 resources/ 读取，找不到回退原绝对路径。

打包成便携版后，模板、签名图片、两个 CLI 都放在 resources/ 下，随 exe 一起分发。
源码运行或本机旧版仍使用原绝对路径，行为不变。

资源目录约定（相对 exe 所在目录）：
    resources/
        SF6气体密度继电器校验报告模板.docx
        名字/                     签名图片（人名命名）
        camscanner-cli.exe        扫描全能王 CLI
        kdocs-cli.exe             金山文档 CLI
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def app_dir() -> Path:
    """返回程序所在目录（exe 或脚本）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


APP_DIR = app_dir()
RESOURCES = APP_DIR / "resources"


def res(name: str) -> Path:
    """返回 resources 下某个资源路径（不检查存在）。"""
    return RESOURCES / name


def find(name: str, fallback: Path | str) -> Path:
    """优先返回 resources/name（若存在），否则返回 fallback。

    Args:
        name: resources 目录内的相对路径，如 "名字" 或 "camscanner-cli.exe"。
        fallback: 原绝对路径，便携资源缺失时回退。
    Returns:
        实际可用的路径。
    """
    p = RESOURCES / name
    if p.exists():
        return p
    return Path(fallback)


def cli(name: str, exe_name: str, fallback_dir: str) -> Path:
    """定位 CLI：resources 优先 -> LOCALAPPDATA -> PATH。

    Args:
        name: resources 内的文件名（与 exe_name 通常相同）。
        exe_name: LOCALAPPDATA 子目录内的 exe 文件名。
        fallback_dir: LOCALAPPDATA 下的子目录名，如 "camscanner-cli"。
    Returns:
        CLI 可执行文件路径；找不到时返回仅 exe_name（依赖 PATH）。
    """
    p = RESOURCES / name
    if p.is_file():
        return p
    base = os.environ.get("LOCALAPPDATA", "")
    if base:
        old = Path(base) / fallback_dir / exe_name
        if old.is_file():
            return old
    return Path(exe_name)


def selftest_lines() -> list[str]:
    """返回便携资源自检信息（供 生成证书.py 的自检分支打印）。"""
    lines = [f"app_dir = {APP_DIR}", f"resources = {RESOURCES} (exists={RESOURCES.is_dir()})"]
    for n in (
        "SF6气体密度继电器校验报告模板-1.docx",
        "名字",
        "camscanner-cli.exe",
        "kdocs-cli.exe",
    ):
        p = RESOURCES / n
        lines.append(f"  res/{n} = {p.exists()}")
    return lines
