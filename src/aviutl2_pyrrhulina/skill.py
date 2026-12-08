"""MCP サーバーの使い方を AI に伝える、Claude Code 用の skill を書き出す（#45）。

skill は wheel に同梱しているので、書き出したものはツールの版と一致する。
"""

from importlib.resources import files
from pathlib import Path

SKILL_NAME = "aviutl2-script-debug"
SKILL_FILE_NAME = "SKILL.md"


def skill_text() -> str:
    """同梱している skill の本文。"""
    return (
        files("aviutl2_pyrrhulina")
        .joinpath("skills", SKILL_NAME, SKILL_FILE_NAME)
        .read_text(encoding="utf-8")
    )


def write_skill(skills_dir: Path) -> tuple[Path, str]:
    """skills_dir / <skill の名前> / SKILL.md に skill を書き出し、書いた場所と、したことを返す。

    skills_dir には、Claude Code の skill のフォルダ（プロジェクトなら .claude/skills）を渡す。
    すでにあれば置き換える（利用者のリポジトリなら、変わったところは Git の差分で見られる）。
    """
    path = skills_dir / SKILL_NAME / SKILL_FILE_NAME
    text = skill_text()
    if not path.exists():
        action = "書き出しました"
    elif path.read_text(encoding="utf-8") == text:
        return path, "すでに最新です"
    else:
        action = "新しい内容に置き換えました"
    path.parent.mkdir(parents=True, exist_ok=True)
    # 改行を変えずに書く（Windows でも LF のまま。Git の差分に改行の違いが出ないようにする）。
    path.write_text(text, encoding="utf-8", newline="\n")
    return path, action
