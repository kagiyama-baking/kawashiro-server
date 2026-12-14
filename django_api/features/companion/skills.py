"""スキル（AgentSkill）を、実行ごとの遅延 capability にする.

PydanticAI の on-demand capability を使う。モデルにはスキル名と説明の一覧（カタログ）だけを
見せ、モデルが組み込みの `load_capability` ツールで読み込んだスキルの本文だけを、その後の
リクエストに system として入れる。説明と本文は、capability を組み立てるときに、スキル名と
同じ名前の Langfuse のスキル（Skills）の SKILL.md からスキルのラベルで取る
（`integrations.llm.skills.resolve_skill`。フォールバックはない）。取れないか本文が空の
スキルは、error ログを出して一覧から外す。

スキルを指定した実行では capability を使わず、本文を実行の指示の末尾に足す
（`skill_instructions`）。
"""

import logging
from collections.abc import Sequence

from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import (
    LoadCapabilityCallPart,
    LoadCapabilityReturnPart,
    ModelMessage,
)

from integrations.langfuse.exceptions import PromptUnavailableError
from integrations.llm.models import AgentSkill
from integrations.llm.skills import resolve_skill, resolve_skill_body

from .agent import CompanionDeps

logger = logging.getLogger(__name__)

# スキルを指定した実行で、本文の前に置く見出し
_SKILL_SECTION_HEADING = "# 今回の手順"


def skill_instructions(skill: AgentSkill) -> str:
    """指定したスキルの本文を取り、実行の指示の末尾に足す節にする.

    遅延しない capability の指示は実行の指示（システムプロンプト）より前に置かれるので、
    スキルを指定した実行では capability にせず、この節をシステムプロンプト・方針の後ろに足す。
    Langfuse と通信する同期関数なので、イベントループの外で呼ぶ。

    Args:
        skill: 指定したスキル

    Returns:
        見出しと本文

    Raises:
        PromptUnavailableError: 本文を取れないか、空（空白だけ）の場合
    """
    return f"{_SKILL_SECTION_HEADING}\n\n{resolve_skill_body(skill)}"


def build_skill_capabilities(
    skills: Sequence[AgentSkill],
) -> list[Capability[CompanionDeps]]:
    """スキルを、モデルが読み込むまで本文を送らない capability にする（並びはそのまま）.

    説明と本文は、ここで Langfuse のスキルから取る（スキルごとに 1 回。実行の途中では取りに
    行かない）。取れないか本文が空のスキルは、error ログを出して外し、残りのスキルで続ける
    （1 件の登録の誤りで実行ごと止めない）。capability は取った本文を持つので、実行ごとに
    組み立てて渡す（使い回すと前の実行で取った本文のままになる）。
    Langfuse と通信する同期関数なので、イベントループの外で呼ぶ。

    Args:
        skills: 使うスキル（有効なものだけを、カタログに載せたい順で渡す）

    Returns:
        使えるスキルごとの capability（id はスキル名、カタログの説明は SKILL.md の
        frontmatter の description）
    """
    capabilities: list[Capability[CompanionDeps]] = []
    for skill in skills:
        try:
            resolved = resolve_skill(skill)
        except PromptUnavailableError as exc:
            logger.error("スキルを使えないので、一覧から外します: %s", exc)
            continue
        capabilities.append(
            Capability(
                id=skill.name,
                description=resolved.description or None,
                instructions=resolved.body,
                defer_loading=True,
            )
        )
    return capabilities


def loaded_skill(messages: Sequence[ModelMessage]) -> str | None:
    """最初に読み込みに成功したスキルの名前を返す（なければ None）.

    モデルの `load_capability` の呼び出しは `LoadCapabilityCallPart` になり、成功した戻り値だけが
    `LoadCapabilityReturnPart` になる（不明な名前・読み込み済みなどの失敗は、再試行を求める
    普通の `ToolReturnPart`）。呼び出しと成功した戻り値を `tool_call_id` で突き合わせる。

    Args:
        messages: 実行の履歴（`AgentRunResult.all_messages()` など）

    Returns:
        スキル名（capability の id）
    """
    parts = [part for message in messages for part in message.parts]
    requested = {
        part.tool_call_id: part.capability_id
        for part in parts
        if isinstance(part, LoadCapabilityCallPart)
    }
    return next(
        (
            capability_id
            for part in parts
            if isinstance(part, LoadCapabilityReturnPart)
            and (capability_id := requested.get(part.tool_call_id)) is not None
        ),
        None,
    )
