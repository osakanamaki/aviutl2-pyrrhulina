"""MCP サーバーと一緒に配る Claude Code 用の skill（#45）を確かめる。"""

import asyncio
import re
from pathlib import Path

import pytest
from mcp import Client

from aviutl2_pyrrhulina.environment import Environment
from aviutl2_pyrrhulina.mcp_server import build_server, main
from aviutl2_pyrrhulina.skill import SKILL_NAME, skill_text, write_skill
from aviutl2_pyrrhulina.workbench import Workbench


def test_skill_has_front_matter_with_its_folder_name() -> None:
    # Claude Code は、先頭の --- で囲んだ name と description で skill を見分けて使う。
    match = re.match(r"^---\n(.*?)\n---\n", skill_text(), flags=re.DOTALL)

    assert match is not None
    front_matter = match.group(1)
    assert f"name: {SKILL_NAME}\n" in front_matter + "\n"
    assert re.search(r"^description: .+", front_matter, flags=re.MULTILINE)


def test_skill_mentions_every_tool() -> None:
    # ツールを足したり名前を変えたりしたら、skill も直す（AI に伝わらないままになるため）。
    async def tool_names() -> set[str]:
        workbench = Workbench(lambda root: Environment(root), Path("unused"))
        async with Client(build_server(workbench)) as client:
            return {tool.name for tool in (await client.list_tools()).tools}

    text = skill_text()
    missing = [name for name in sorted(asyncio.run(tool_names())) if f"`{name}`" not in text]

    assert missing == []


def test_write_skill_writes_then_reports_up_to_date(tmp_path: Path) -> None:
    path, first = write_skill(tmp_path)
    _, second = write_skill(tmp_path)

    assert path == tmp_path / SKILL_NAME / "SKILL.md"
    assert path.read_text(encoding="utf-8") == skill_text()
    assert first == "書き出しました"
    assert second == "すでに最新です"


def test_write_skill_replaces_old_content(tmp_path: Path) -> None:
    path = tmp_path / SKILL_NAME / "SKILL.md"
    path.parent.mkdir()
    path.write_text("古い内容\n", encoding="utf-8")

    _, action = write_skill(tmp_path)

    assert action == "新しい内容に置き換えました"
    assert path.read_text(encoding="utf-8") == skill_text()


def test_write_skill_from_command_does_not_need_aviutl2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    main(["--app", str(tmp_path / "no-aviutl2"), "--write-skill", str(tmp_path / "skills")])

    assert (tmp_path / "skills" / SKILL_NAME / "SKILL.md").exists()
    assert "skill を書き出しました" in capsys.readouterr().out
