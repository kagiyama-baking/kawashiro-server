"""Langfuse のプロンプト・スキルの取得とセッションの伝播."""

import logging
import re
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from .exceptions import LangfusePromptError, LangfuseSkillError

logger = logging.getLogger(__name__)

# スキルの手順を書くファイル（Agent Skills の規約。スキルのフォルダの直下に置く）
_SKILL_FILE = "SKILL.md"
# SKILL.md の先頭の frontmatter（`---` の行で挟んだ YAML）。本文の途中の `---` には合わない
_FRONTMATTER = re.compile(
    r"\A---[ \t]*\r?\n(?:.*?\r?\n)?---[ \t]*(?:\r?\n|\Z)", re.DOTALL
)
# 取ったスキルを使い回す時間（秒）。SDK のプロンプトのキャッシュの既定に合わせる
SKILL_CACHE_TTL_SECONDS = 60


def fetch_text_prompt(
    name: str, *, label: str, variables: Mapping[str, Any] | None = None
) -> str:
    """Langfuse の Text 型プロンプトを名前とラベルで取り、本文を返す.

    プロジェクトで Langfuse のプロンプトを取る唯一の経路（Prompts のプロンプトの
    `integrations.llm.prompts.resolve_prompt_text` が使う。スキルの本文は `fetch_skill`）。
    フォールバックはなく、取れなければ例外にする。`variables` を渡すと、本文の `{{x}}` を SDK の compile で展開する（値は str に
    する。渡していない変数の `{{x}}` は残る）。None（既定）なら展開せず、本文をそのまま返す。

    SDK 自身のプロンプトキャッシュの挙動は変えない。TTL（既定 60 秒）を過ぎた
    ものも返しつつ裏で取り直すので、一度取れた後は取得に失敗しても古い本文が
    返る。例外になるのは、プロセス内のキャッシュにまだ無いとき（初回や、
    Langfuse で見つからなくなってキャッシュから外れた後）だけ。

    Args:
        name: Langfuse 上のプロンプト名
        label: 取得するラベル（production / staging など）
        variables: 本文に差し込む変数（None なら展開しない）

    Returns:
        プロンプト本文（`variables` が None なら未展開）

    Raises:
        LangfusePromptError: langfuse を import できない・Langfuse に届かない・
            未登録・Text 型でないとき。取得の失敗は元の例外を __cause__ に持つ。
    """
    try:
        from langfuse import get_client
        from langfuse.model import TextPromptClient

        prompt = get_client().get_prompt(name, label=label)
    except Exception as exc:
        logger.warning(
            "Langfuseプロンプト取得失敗: %s (label=%s)", name, label, exc_info=True
        )
        raise LangfusePromptError(
            f"Langfuse からプロンプトを取得できませんでした: {name} (label={label})"
        ) from exc

    if not isinstance(prompt, TextPromptClient):
        prompt_type = type(prompt).__name__
        logger.warning(
            "Text 型ではないプロンプトは未対応: %s (label=%s, type=%s)",
            name,
            label,
            prompt_type,
        )
        raise LangfusePromptError(
            f"Text 型ではないプロンプトは使えません: {name} "
            f"(label={label}, type={prompt_type})"
        )

    if variables is None:
        return prompt.prompt
    return prompt.compile(**variables)


@dataclass(frozen=True)
class LangfuseSkill:
    """Langfuse から取ったスキルの版.

    Attributes:
        name: スキル名
        version: 版の番号
        description: スキルの説明（SKILL.md の frontmatter の description）
        body: SKILL.md の本文（frontmatter と前後の空白を除いたもの。空のこともある）
    """

    name: str
    version: int
    description: str
    body: str


# (スキル名, ラベル) → (取った時刻, スキル)。SDK はスキルをキャッシュしないので、ここで持つ
_skill_cache: dict[tuple[str, str], tuple[float, LangfuseSkill]] = {}


def clear_skill_cache() -> None:
    """取ったスキルのキャッシュを空にする（テスト用）."""
    _skill_cache.clear()


def fetch_skill(name: str, *, label: str, fresh: bool = False) -> LangfuseSkill:
    """Langfuse のスキルを名前とラベルで取り、SKILL.md の本文と説明を返す.

    プロジェクトで Langfuse のスキルを取る唯一の経路（実行の経路は
    `integrations.llm.skills.resolve_skill`、admin の説明の取り込みは `fresh=True` で使う）。
    フォールバックはなく、取れなければ例外にする。付属ファイル（SKILL.md 以外）は読まない。

    取ったスキルはプロセス内に `SKILL_CACHE_TTL_SECONDS` 秒だけ持つ。過ぎたらその場で
    取り直し、取り直しに失敗したら warning を出して前に取ったものを返す。そのラベルの版が
    見つからなくなったときだけは、前のものを返さずに忘れる。例外になるのは、キャッシュに
    まだ無いとき（初回や、忘れた後）の失敗。

    `fresh=True` は、Langfuse のいまの内容が要るとき用（直した直後の取り込みなど）。期限内
    でも取り直し、失敗したら前に取ったものを返さずに例外にする。取れたものはキャッシュに
    入れ、失敗しても前に取ったものは忘れない（版が見つからないときを除く）。

    Langfuse と通信する同期関数なので、イベントループの外で呼ぶ。

    Args:
        name: Langfuse 上のスキル名
        label: 取得するラベル（production / staging など）
        fresh: True なら、前に取ったものを使わずに取り直す

    Returns:
        スキルの版（本文は空のこともある。空かどうかは呼び出し側が判断する）

    Raises:
        LangfuseSkillError: langfuse を import できない・Langfuse に届かない・そのラベルの
            版がない・SKILL.md の本文が返らないとき。取得の失敗は元の例外を __cause__ に持つ。
    """
    key = (name, label)
    cached = None if fresh else _skill_cache.get(key)
    now = time.monotonic()
    if cached is not None and now - cached[0] < SKILL_CACHE_TTL_SECONDS:
        return cached[1]

    try:
        skill = _read_skill(name, label)
    except Exception as exc:
        if _is_not_found(exc):
            _skill_cache.pop(key, None)
        elif cached is not None:
            logger.warning(
                "Langfuseスキルの取り直しに失敗（前に取った版を使います）: %s (label=%s)",
                name,
                label,
                exc_info=True,
            )
            return cached[1]
        if isinstance(exc, LangfuseSkillError):
            raise
        logger.warning(
            "Langfuseスキル取得失敗: %s (label=%s)", name, label, exc_info=True
        )
        raise LangfuseSkillError(
            f"Langfuse からスキルを取得できませんでした: {name} (label={label})"
        ) from exc

    _skill_cache[key] = (now, skill)
    return skill


def _is_not_found(exc: Exception) -> bool:
    """Langfuse が「見つからない」と答えた例外かを返す（langfuse を import できなければ False）."""
    try:
        from langfuse.api import NotFoundError
    except ImportError:
        return False
    return isinstance(exc, NotFoundError)


def _read_skill(name: str, label: str) -> LangfuseSkill:
    """Langfuse からスキルの版を取り、SKILL.md の frontmatter を除いて返す（キャッシュしない）."""
    from langfuse import get_client

    version = get_client().api.skills.get(name, label=label, include_content=True)
    content = next(
        (file.content for file in version.files if file.path == _SKILL_FILE), None
    )
    if content is None:
        logger.warning(
            "スキルに %s の本文がありません: %s (label=%s)", _SKILL_FILE, name, label
        )
        raise LangfuseSkillError(
            f"スキルに {_SKILL_FILE} の本文がありません: {name} (label={label})"
        )
    return LangfuseSkill(
        name=version.name,
        version=version.version,
        description=version.description,
        body=_FRONTMATTER.sub("", content, count=1).strip(),
    )


@contextmanager
def langfuse_session(session_id: str | None) -> Iterator[None]:
    """中で実行する処理のトレースと配下の観測に、Langfuse のセッション ID を伝播する.

    Langfuse の Sessions (https://langfuse.com/docs/observability/features/sessions)
    で、同じセッションのトレースをまとめて表示するためのもの。SDK 4 系以降は属性の
    伝播が with 文（`propagate_attributes`）になったので、本処理をこの中で実行する。
    伝播は、入った時点の現在のスパン（`@observe` の関数の中ならそのスパン）と、
    中で始まるスパンに付く。

    `session_id` が None か空文字なら何もしない。伝播の開始・解除に失敗しても
    warning ログを出すだけで、本処理は続ける（本処理の例外はそのまま送出する）。

    Args:
        session_id: Langfuse のセッション ID（例: チャットセッションの UUID）
    """
    context = None
    if session_id:
        try:
            from langfuse import propagate_attributes

            context = propagate_attributes(session_id=str(session_id))
            context.__enter__()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Langfuse session_id 設定失敗: %s", exc)
            context = None
    try:
        yield
    finally:
        if context is not None:
            try:
                context.__exit__(None, None, None)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Langfuse session_id 解除失敗: %s", exc)
