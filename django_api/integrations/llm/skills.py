"""Agent Skills（AgentSkill）の説明と本文の取得（全エージェント共通）."""

from integrations.langfuse.client import LangfuseSkill, fetch_skill
from integrations.langfuse.exceptions import LangfuseSkillError, PromptUnavailableError

from .models import AgentSkill


def resolve_skill(skill: AgentSkill) -> LangfuseSkill:
    """スキルの説明と本文を Langfuse のスキルから取り、取れないか本文が空なら例外にする.

    スキル名と同じ名前の Langfuse のスキル（Skills）を、スキルのラベルで取る。説明は
    SKILL.md の frontmatter の description、本文は frontmatter を除いたもの。フォールバックは
    ない。変数は展開しない。取ったスキルは `fetch_skill` がプロセス内に 60 秒持つ（取り直しに
    失敗したら前のものを返す）。Langfuse と通信する同期関数なので、イベントループの外で呼ぶ。

    Args:
        skill: 取るスキル

    Returns:
        Langfuse のスキルの版（本文は前後の空白を除いたもので、空ではない）

    Raises:
        PromptUnavailableError: 取れない場合（元の LangfuseSkillError を `__cause__` に
            持つ）か、本文が空（空白だけ）の場合
    """
    try:
        resolved = fetch_skill(skill.name, label=skill.label)
    except LangfuseSkillError as exc:
        raise PromptUnavailableError(skill.name, reason=str(exc)) from exc
    if not resolved.body:
        raise PromptUnavailableError(skill.name, reason="本文が空です")
    return resolved


def resolve_skill_body(skill: AgentSkill) -> str:
    """スキルの本文を Langfuse のスキルから取る（`resolve_skill` の本文だけを返す）.

    Args:
        skill: 本文を取るスキル

    Returns:
        前後の空白を除いた本文

    Raises:
        PromptUnavailableError: 取れない場合か、本文が空（空白だけ）の場合
    """
    return resolve_skill(skill).body
