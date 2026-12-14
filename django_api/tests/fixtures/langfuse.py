"""Langfuse のプロンプトとスキルの取得の代役."""

import datetime as dt

from langfuse.api import NotFoundError, SkillFile, SkillVersion
from langfuse.model import Prompt_Text, TextPromptClient

# 代役のスキルの説明（SKILL.md の frontmatter と、SkillVersion の description に入れる）
FAKE_SKILL_DESCRIPTION = "代役のスキルの説明"


def skill_version(
    name: str,
    files: dict[str, str | None],
    *,
    label: str = "production",
    description: str = FAKE_SKILL_DESCRIPTION,
    version: int = 1,
) -> SkillVersion:
    """SDK が返すのと同じスキルの版（実物）を作る.

    Args:
        name: スキル名
        files: ファイルのパス → 本文（None なら本文を含めない）
        label: この版に付いているラベル
        description: スキルの説明
        version: 版の番号
    """
    now = dt.datetime(2026, 12, 1, tzinfo=dt.UTC)
    return SkillVersion(
        id=f"skill-{name}-{version}",
        created_at=now,
        updated_at=now,
        project_id="project",
        created_by="tester",
        name=name,
        description=description,
        frontmatter={"name": name, "description": description},
        version=version,
        tags=[],
        labels=[label],
        files=[
            SkillFile(
                id=f"file-{index}",
                path=path,
                blob_id=f"blob-{index}",
                sha256hash=f"hash-{index}",
                content_type="text/markdown",
                content_length=len((content or "").encode()),
                content=content,
            )
            for index, (path, content) in enumerate(files.items())
        ],
    )


class _FakeSkillsApi:
    """`api.skills.get` だけを持つ代役（入れたスキルだけを返す）."""

    def __init__(self, skills: dict[tuple[str, str], str]):
        self._skills = skills

    def get(
        self,
        skill_name: str,
        *,
        label: str = "production",
        include_content: bool = False,
        **_options,
    ) -> SkillVersion:
        """SDK と同じスキルの版を返す（ない名前・ラベルは SDK と同じ例外）.

        入れた本文は、`---` で始まればそのまま SKILL.md の内容にし、そうでなければ
        frontmatter（name と description）を前に付ける。付属ファイルも 1 つ持たせる。
        """
        try:
            body = self._skills[(skill_name, label)]
        except KeyError:
            raise NotFoundError(
                body={"message": f"Skill not found: {skill_name} (label={label})"}
            ) from None
        skill_md = (
            body
            if body.startswith("---")
            else (
                f"---\nname: {skill_name}\n"
                f"description: {FAKE_SKILL_DESCRIPTION}\n---\n\n{body}"
            )
        )
        files = {"references/notes.md": "付属ファイル", "SKILL.md": skill_md}
        if not include_content:
            files = dict.fromkeys(files)
        return skill_version(skill_name, files, label=label)


class _FakeApi:
    """`api.skills` だけを持つ代役."""

    def __init__(self, skills: dict[tuple[str, str], str]):
        self.skills = _FakeSkillsApi(skills)


class FakeLangfuse:
    """`get_prompt` と `api.skills.get` を持つ Langfuse のクライアントの代役.

    Attributes:
        prompts: `(プロンプト名, ラベル) → 本文`。入れたプロンプトだけを返す
        skills: `(スキル名, ラベル) → SKILL.md の本文`。入れたスキルだけを返す
    """

    def __init__(
        self,
        prompts: dict[tuple[str, str], str] | None = None,
        skills: dict[tuple[str, str], str] | None = None,
    ):
        self.prompts = {} if prompts is None else prompts
        self.skills = {} if skills is None else skills
        self.api = _FakeApi(self.skills)

    def get_prompt(
        self, name: str, *, label: str = "production", **_options
    ) -> TextPromptClient:
        """SDK と同じ Text 型のプロンプトを返す（ない名前・ラベルは SDK と同じ例外）."""
        try:
            body = self.prompts[(name, label)]
        except KeyError:
            raise NotFoundError(
                body={"message": f"Prompt not found: {name} (label={label})"}
            ) from None
        return TextPromptClient(
            Prompt_Text(
                name=name,
                prompt=body,
                version=1,
                config={},
                labels=[label],
                tags=[],
                type="text",
            )
        )
