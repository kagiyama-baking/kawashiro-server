"""Langfuse のプロンプト・スキルの取得と、セッション・スキルの記録."""

import logging
import re
import time
from collections.abc import Iterator, Mapping, Sequence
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
# スキルの読み込みを記録するツールの観測の名前。Langfuse は、決まった名前のツールの観測だけを
# スキルの読み込みと数える（loadSkill はその 1 つ。PydanticAI の load_capability は数えない）
_SKILL_LOAD_TOOL = "loadSkill"
# スキルの取得では、SDK に再試行させない。SDK の既定は 5xx・429 の応答で 2 回まで待って
# 試し直す（`Retry-After` があれば 1 回に最大 60 秒）ので、リクエストの中で長く待ちうる。
# 失敗したら、前に取ったものを返すか、その場で例外にする。1 回の取得は SDK のタイムアウト
# （既定 5 秒。接続・応答待ちなどの段階ごとで、名前解決の待ちは含まない）で打ち切られる
_SKILL_REQUEST_OPTIONS = {"max_retries": 0}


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
    取り直し、取り直しに失敗したら warning を出して前に取ったものを返す。失敗した後は、
    次の `SKILL_CACHE_TTL_SECONDS` 秒が過ぎるまで取り直さない（Langfuse に届かない間、
    呼ばれるたびに待たない）。そのラベルの版が見つからなくなったときだけは、前のものを
    返さずに忘れる。例外になるのは、キャッシュにまだ無いとき（初回や、忘れた後）の失敗。
    SDK には再試行させないので、1 回の取得は SDK のタイムアウト（既定 5 秒。接続・応答待ち
    などの段階ごと）で打ち切られる。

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
    if cached is not None and _now() - cached[0] < SKILL_CACHE_TTL_SECONDS:
        return cached[1]

    try:
        skill = _read_skill(name, label)
    except Exception as exc:
        not_found = _is_not_found(exc)
        if not_found:
            _skill_cache.pop(key, None)
        elif cached is not None:
            logger.warning(
                "Langfuseスキルの取り直しに失敗（前に取った版を使います）: %s (label=%s)",
                name,
                label,
                exc_info=True,
            )
            # 失敗も覚える。次に取り直すのは、いまから TTL の後。応答を待つ間にほかの
            # 呼び出しが入れ直していたら（新しい版かもしれない）、それには触らない
            if _skill_cache.get(key) is cached:
                _skill_cache[key] = (_now(), cached[1])
            return cached[1]
        if isinstance(exc, LangfuseSkillError):
            raise
        if not_found:
            # 登録の誤り（名前・ラベルの違い）なので、スタックは付けない
            logger.warning(
                "Langfuse にスキルの版がありません: %s (label=%s)", name, label
            )
        else:
            logger.warning(
                "Langfuseスキル取得失敗: %s (label=%s)", name, label, exc_info=True
            )
        raise LangfuseSkillError(
            f"Langfuse からスキルを取得できませんでした: {name} (label={label})"
        ) from exc

    _skill_cache[key] = (_now(), skill)
    return skill


def _now() -> float:
    """キャッシュの期限を数える時計（秒。単調増加）."""
    return time.monotonic()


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

    version = get_client().api.skills.get(
        name,
        label=label,
        include_content=True,
        request_options=_SKILL_REQUEST_OPTIONS,
    )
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
    attributes = {"session_id": str(session_id)} if session_id else {}
    with _propagating("session_id", attributes):
        yield


class SkillUsage:
    """スキルの読み込みを Langfuse に記録するもの（`langfuse_skill_usage` が with 文で返す）.

    読み込みの版は、Langfuse が観測に付いた使えるスキルの一覧から引く。一覧を伝えている
    間（with 文の中）にしか記録できないよう、with 文が返すオブジェクトのメソッドにしている。
    """

    def record_load(self, skill: LangfuseSkill) -> None:
        """スキルの本文をモデルに渡したことを、読み込みとして記録する.

        現在のスパンの配下に、`loadSkill` という名前のツールの観測を 1 つ作って閉じる
        （入力はスキル名、出力は名前と版。本文は生成の入力に入っているので、ここには
        入れない）。記録に失敗しても warning ログを出すだけで、例外にしない。

        Args:
            skill: 本文をモデルに渡したスキル（Langfuse から取った版）
        """
        try:
            from langfuse import get_client

            get_client().start_observation(
                name=_SKILL_LOAD_TOOL,
                as_type="tool",
                input={"name": skill.name},
                output={"name": skill.name, "version": skill.version},
            ).end()
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Langfuse にスキルの読み込みを記録できませんでした: %s (%s)",
                skill.name,
                exc,
            )


@contextmanager
def langfuse_skill_usage(available: Sequence[LangfuseSkill]) -> Iterator[SkillUsage]:
    """中で実行する処理の観測に、使えるスキル（名前と版）を伝え、読み込みを記録できるようにする.

    Langfuse の Skills の利用状況（スキルの版ごとの Available / Loaded）に数えられるように
    するもの。Langfuse は、生成の観測に付いた一覧を Available と数える。伝播は、入った
    時点の現在のスパンと、中で始まるスパン（PydanticAI の生成のスパンを含む）に付く。
    スキルの本文をモデルに渡したら、返ってきたオブジェクトの `record_load` で読み込み
    （Loaded）を記録する。

    `available` が空なら伝播は始めない（空の一覧は送らない）。伝播の開始・解除に失敗しても
    warning ログを出すだけで、本処理は続ける（本処理の例外はそのまま送出する）。

    Args:
        available: モデルが使えるスキル（Langfuse から取った版）

    Yields:
        読み込みを記録するオブジェクト
    """
    catalog = [{"name": skill.name, "version": skill.version} for skill in available]
    attributes = {"skills_available": catalog} if catalog else {}
    with _propagating("skills_available", attributes):
        yield SkillUsage()


@contextmanager
def _propagating(label: str, attributes: Mapping[str, Any]) -> Iterator[None]:
    """中で実行する処理の観測に、Langfuse の属性を伝播する（失敗しても本処理は続ける）.

    `attributes` が空なら何もしない。伝播の開始・解除に失敗したら、`label` を付けた
    warning ログを出す。
    """
    context = None
    if attributes:
        try:
            from langfuse import propagate_attributes

            context = propagate_attributes(**attributes)
            context.__enter__()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Langfuse %s 設定失敗: %s", label, exc)
            context = None
    try:
        yield
    finally:
        if context is not None:
            try:
                context.__exit__(None, None, None)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Langfuse %s 解除失敗: %s", label, exc)
