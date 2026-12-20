"""Talk のチャットのサービス（プロンプトの確定・応答・タイトル・音声合成）."""

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from langfuse import get_client, observe

from integrations.langfuse.client import (
    LangfuseSkill,
    langfuse_session,
    langfuse_skill_usage,
)
from integrations.llm.config import get_llm_settings
from integrations.llm.prompts import resolve_prompt_text
from integrations.llm.runtime import run_agent_sync, stream_text_sync
from integrations.llm.skills import resolve_skill
from integrations.tts.client import TTSClient, TTSResult

from .llm_agents import TALK_CHAT_AGENT, TALK_TITLE_AGENT, split_conversation

if TYPE_CHECKING:
    from integrations.llm.models import AgentSkill

    from .models import TalkSetting

logger = logging.getLogger(__name__)

# チャットのシーン（スキル）の本文の前に置く見出し
SCENE_SECTION_HEADING = "# シーン設定"


@dataclass(frozen=True)
class ChatPrompt:
    """確定したチャットのプロンプト.

    Attributes:
        system_prompt: system プロンプト（シーンがあれば、その節を足したもの）
        scene: system プロンプトに本文を入れたシーンのスキル（Langfuse から取った版。
            シーンがなければ None）
    """

    system_prompt: str
    scene: LangfuseSkill | None = None


class TalkService:
    """Talk のチャットのサービス."""

    def __init__(self):
        """サービスを初期化."""
        self._tts_client = None

    @property
    def tts_client(self) -> TTSClient:
        """TTSクライアントを取得（遅延初期化）."""
        if self._tts_client is None:
            self._tts_client = TTSClient()
        return self._tts_client

    # LLM 応答の最大トークン数。コスト/サイズの上限を強制し、
    # クライアントから無制限に引き出されないようにする。
    CHAT_MAX_OUTPUT_TOKENS = 1024

    def prepare_chat_prompt(
        self, setting: "TalkSetting", skill: "AgentSkill | None" = None
    ) -> ChatPrompt:
        """チャットの system プロンプトを確定する（LLM を呼ぶ前の検証を含む）.

        LLM の設定を先に確かめ（Langfuse に問い合わせる前に止める）、Talk 設定の
        システムプロンプトの本文を Langfuse から取る。シーン（スキル）があれば、その本文も
        Langfuse から取り、「# シーン設定」の節として後ろに足す。どちらもフォールバックは
        なく、変数は展開しない。応答のストリームを始める前に呼び、失敗を通常の HTTP
        ステータスで返せるようにする。

        Args:
            setting: チャットの Talk 設定
            skill: チャットのシーン（なしなら None）

        Returns:
            system プロンプト（シーンがあれば、その節を足したもの）と、シーンのスキルの版

        Raises:
            LLMConfigurationError: LLM 設定がない場合
            PromptUnavailableError: システムプロンプトかシーンの本文を Langfuse から
                取れないか、空の場合
        """
        get_llm_settings("talk")
        system_prompt = resolve_prompt_text(setting.system_prompt)
        if skill is None:
            return ChatPrompt(system_prompt=system_prompt)
        scene = resolve_skill(skill)
        return ChatPrompt(
            system_prompt=f"{system_prompt}\n\n{SCENE_SECTION_HEADING}\n\n{scene.body}",
            scene=scene,
        )

    # 入力は記録しない（会話の本文と、シーンの本文を持つ prompt を Langfuse のスパンに残さない）
    @observe(name="talk/chat", capture_input=False)
    def stream_chat_reply(
        self,
        prompt: ChatPrompt,
        messages: list[dict[str, str]],
        *,
        session_id: str | None = None,
    ) -> Iterator[str]:
        """過去の会話を引き継いで応答を生成し、本文の増分を順に返す.

        `messages` はそのまま LLM に渡す（user メッセージ内の変数 `{{datetime}}` などは
        展開しない）。本文のない応答は増分なしで正常に終わる。`close()` で閉じると
        LLM への接続もその場で閉じる。

        シーンがあれば、応答を流す前に、Langfuse にそのスキルを記録する（Skills の利用状況の
        「使えた」と「読み込んだ」、talk/chat のスパンのメタデータ `skill`・`skill_version`）。
        本文を system プロンプトに入れてモデルに渡すので、その時点で読み込みとする（モデルの
        呼び出しが失敗しても残る）。

        Args:
            prompt: `prepare_chat_prompt` で確定したプロンプト（system プロンプトとシーン）
            messages: 会話履歴 `[{"role": "user"|"assistant", "content": ...}]`。
                末尾は user メッセージ
            session_id: Langfuse のセッション ID（チャットセッションの UUID）

        Yields:
            本文の増分

        Raises:
            LLMConfigurationError: LLM 設定がない場合
            LLMClientError: LLM の実行に失敗した場合（`LLMTimeoutError` などを含む）
        """
        logger.info("チャット応答を生成: messages=%d件", len(messages))
        history, user_prompt = split_conversation(messages)
        scene = prompt.scene
        available = [] if scene is None else [scene]
        with langfuse_session(session_id), langfuse_skill_usage(available) as usage:
            if scene is not None:
                usage.record_load(scene)
                _record_scene_metadata(scene)
            yield from stream_text_sync(
                TALK_CHAT_AGENT,
                get_llm_settings("talk"),
                user_prompt=user_prompt,
                deps=prompt.system_prompt,
                message_history=history,
                max_tokens=self.CHAT_MAX_OUTPUT_TOKENS,
            )

    # セッションタイトル要約用の出力上限。20 文字程度に収める想定だが
    # 余裕を持って 60 トークン。
    SESSION_TITLE_MAX_OUTPUT_TOKENS = 60
    SESSION_TITLE_MAX_LENGTH = 50

    @observe(name="talk/generate_session_title")
    def generate_session_title(
        self,
        messages: list[dict[str, str]],
        *,
        session_id: str | None = None,
    ) -> str:
        """会話履歴から短いセッションタイトルを LLM で要約生成する.

        失敗時は空文字を返す（呼び出し側で title 設定をスキップ）。
        """
        with langfuse_session(session_id):
            return self._generate_session_title(messages)

    def _generate_session_title(self, messages: list[dict[str, str]]) -> str:
        """セッションタイトル生成の本体（Langfuse の属性の伝播の中で実行する）."""
        if not messages:
            return ""

        system_prompt = (
            "以下の会話の内容を表す短いタイトルを、日本語で 1 行・"
            "20 文字以内で 1 つだけ出力してください。"
            "出力はタイトル本文のみとし、引用符・記号・前置きは含めないでください。"
        )
        # 履歴が長い場合でもトークンを節約するため先頭 4 件まで利用
        sample = messages[:4]
        joined = "\n".join(f"{m['role']}: {m['content']}" for m in sample)

        try:
            result = run_agent_sync(
                TALK_TITLE_AGENT,
                get_llm_settings("talk"),
                user_prompt=joined,
                instructions=system_prompt,
                max_tokens=self.SESSION_TITLE_MAX_OUTPUT_TOKENS,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("セッションタイトル生成失敗: %s", exc)
            return ""

        title = (result.output or "").strip()
        # 改行・引用符などを軽く正規化、長すぎる場合は丸める
        title = title.splitlines()[0] if title else ""
        title = title.strip("「」\"' 　")
        if len(title) > self.SESSION_TITLE_MAX_LENGTH:
            title = title[: self.SESSION_TITLE_MAX_LENGTH]
        return title

    def synthesize_audio(
        self,
        text: str,
        tts_options: dict[str, Any],
    ) -> TTSResult:
        """テキストから音声を合成."""
        logger.info("TTS音声合成開始")
        tts_result = self.tts_client.synthesize(
            text=text,
            model=tts_options["model"],
            style=tts_options["style"],
            style_weight=tts_options["style_weight"],
            speed=tts_options["speed"],
            sdp_ratio=tts_options["sdp_ratio"],
            noise_scale=tts_options["noise_scale"],
            noise_scale_w=tts_options["noise_scale_w"],
            format=tts_options.get("format", "wav"),
        )
        logger.info(
            "TTS音声合成完了: %d bytes, format=%s",
            len(tts_result.audio_data),
            tts_result.format,
        )
        return tts_result


def _record_scene_metadata(scene: LangfuseSkill) -> None:
    """シーンのスキル名と版を、現在のスパン（talk/chat）のメタデータに残す.

    記録に失敗しても warning ログを出すだけで、応答は続ける。
    """
    try:
        get_client().update_current_span(
            metadata={"skill": scene.name, "skill_version": scene.version}
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Langfuse にシーンのスキルを記録できませんでした: %s (%s)", scene.name, exc
        )
