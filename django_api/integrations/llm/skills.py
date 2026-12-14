"""Agent Skills（AgentSkill）の本文の取得（全エージェント共通）."""

from integrations.langfuse.client import fetch_skill
from integrations.langfuse.exceptions import LangfuseSkillError, PromptUnavailableError

from .models import AgentSkill


def resolve_skill_body(skill: AgentSkill) -> str:
    """スキルの本文を Langfuse のスキルから取り、取れないか空なら例外にする.

    スキル名と同じ名前の Langfuse のスキル（Skills）を、スキルのラベルで取り、SKILL.md の
    本文（frontmatter を除いたもの）を返す。フォールバックはない。変数は展開しない。取った
    スキルは `fetch_skill` がプロセス内に 60 秒持つ（取り直しに失敗したら前の本文を返す）。
    Langfuse と通信する同期関数なので、イベントループの外で呼ぶ。

    Args:
        skill: 本文を取るスキル

    Returns:
        前後の空白を除いた本文

    Raises:
        PromptUnavailableError: 取れない場合（元の LangfuseSkillError を `__cause__` に
            持つ）か、本文が空（空白だけ）の場合
    """
    try:
        text = fetch_skill(skill.name, label=skill.label).body
    except LangfuseSkillError as exc:
        raise PromptUnavailableError(skill.name, reason=str(exc)) from exc
    if not text:
        raise PromptUnavailableError(skill.name, reason="本文が空です")
    return text
