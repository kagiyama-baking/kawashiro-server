"""integrations.llm.skills のテスト（スキルの本文を Langfuse のスキルから取る。フォールバックはない）.

Langfuse は代役（`langfuse_skills`。tests/conftest.py）にし、(スキル名, ラベル) で
入れた SKILL.md の本文だけを返させる。
"""

import pytest

from integrations.langfuse.client import LangfuseSkill
from integrations.langfuse.exceptions import LangfuseSkillError, PromptUnavailableError
from integrations.llm.skills import resolve_skill, resolve_skill_body
from tests.fixtures.factories import AgentSkillFactory
from tests.fixtures.langfuse import skill_md

MORNING_BODY = "天気と今日の予定に触れて、朝のあいさつをする"
# 本文を置く Langfuse のスキルの名前（スキル名そのもの）
MORNING_SKILL = "good-morning"
EMPTY_TEXTS = ["", " \n\t "]


@pytest.mark.unit
class TestResolveSkillBody:
    """resolve_skill_body（スキルの本文を Langfuse のスキルから取る。フォールバックはない）."""

    def test_resolve_skill_body_returns_skill_md_body_of_version_with_skill_label(
        self, langfuse_skills, langfuse_prompts
    ):
        """スキル名と同じ名前の Langfuse のスキルをスキルのラベルで取り、SKILL.md の本文を返す.

        frontmatter と前後の空白は除く。同じ名前の text プロンプトは使わない。
        """
        langfuse_prompts[(MORNING_SKILL, "staging")] = "text プロンプトの本文"
        langfuse_skills[(MORNING_SKILL, "staging")] = f"\n  {MORNING_BODY}\n"
        langfuse_skills[(MORNING_SKILL, "production")] = "production の本文"
        skill = AgentSkillFactory.build(name="good-morning", label="staging")

        assert resolve_skill_body(skill) == MORNING_BODY

    @pytest.mark.parametrize("body", EMPTY_TEXTS)
    def test_resolve_skill_body_with_empty_body_raises_error_with_prompt_name(
        self, langfuse_skills, body
    ):
        """本文が空（空白だけ）なら、スキル名を持つ PromptUnavailableError を送出する."""
        langfuse_skills[(MORNING_SKILL, "staging")] = body

        with pytest.raises(PromptUnavailableError) as exc_info:
            resolve_skill_body(AgentSkillFactory.build(name="good-morning"))

        assert (exc_info.value.prompt_name, exc_info.value.reason) == (
            MORNING_SKILL,
            "本文が空です",
        )

    def test_resolve_skill_body_without_prompt_for_label_raises_error_with_cause(
        self, langfuse_skills
    ):
        """スキルのラベルの版がなければ PromptUnavailableError（ほかのラベルは使わない）.

        取得の失敗（LangfuseSkillError）はそのまま出さず、原因（`__cause__`）として持つ。
        """
        langfuse_skills[(MORNING_SKILL, "production")] = MORNING_BODY
        skill = AgentSkillFactory.build(name="good-morning", label="staging")

        with pytest.raises(PromptUnavailableError) as exc_info:
            resolve_skill_body(skill)

        assert exc_info.value.prompt_name == MORNING_SKILL
        assert isinstance(exc_info.value.__cause__, LangfuseSkillError)

    def test_resolve_skill_body_when_langfuse_unreachable_raises_error_with_reason(
        self, langfuse_unreachable
    ):
        """Langfuse に届かなければ PromptUnavailableError（理由に取得の失敗を書く）."""
        with pytest.raises(PromptUnavailableError, match=MORNING_SKILL) as exc_info:
            resolve_skill_body(AgentSkillFactory.build(name="good-morning"))

        cause = exc_info.value.__cause__
        assert isinstance(cause, LangfuseSkillError)
        assert exc_info.value.reason == str(cause)


@pytest.mark.unit
class TestResolveSkill:
    """resolve_skill（スキルの説明と本文を Langfuse のスキルから取る。フォールバックはない）."""

    def test_resolve_skill_returns_description_and_body_of_version_with_skill_label(
        self, langfuse_skills
    ):
        """スキルのラベルの版の、SKILL.md の説明（frontmatter）と本文を返す."""
        langfuse_skills[(MORNING_SKILL, "staging")] = skill_md(
            "朝のあいさつ（「おはよう」など）", MORNING_BODY
        )
        skill = AgentSkillFactory.build(name="good-morning", label="staging")

        assert resolve_skill(skill) == LangfuseSkill(
            name="good-morning",
            version=1,
            description="朝のあいさつ（「おはよう」など）",
            body=MORNING_BODY,
        )

    @pytest.mark.parametrize("body", EMPTY_TEXTS)
    def test_resolve_skill_with_empty_body_raises_error_with_skill_name(
        self, langfuse_skills, body
    ):
        """本文が空（空白だけ）なら、スキル名を持つ PromptUnavailableError を送出する."""
        langfuse_skills[(MORNING_SKILL, "staging")] = body

        with pytest.raises(PromptUnavailableError) as exc_info:
            resolve_skill(AgentSkillFactory.build(name="good-morning"))

        assert exc_info.value.prompt_name == MORNING_SKILL

    def test_resolve_skill_without_version_for_label_raises_error_with_cause(
        self, langfuse_skills
    ):
        """スキルのラベルの版がなければ PromptUnavailableError（原因に LangfuseSkillError）."""
        with pytest.raises(PromptUnavailableError) as exc_info:
            resolve_skill(AgentSkillFactory.build(name="good-morning"))

        assert isinstance(exc_info.value.__cause__, LangfuseSkillError)
