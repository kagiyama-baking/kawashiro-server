"""Langfuse関連の例外."""


class LangfusePromptError(Exception):
    """Langfuseプロンプト取得・コンパイルに関するエラー."""


class LangfuseSkillError(Exception):
    """Langfuse のスキル（SKILL.md）の取得に関するエラー."""


class PromptUnavailableError(Exception):
    """プロンプト（Prompts のプロンプト）か、スキル（Agent Skills）の本文を使えない.

    Langfuse から取れない（`reason` に取得の失敗を書き、元の例外を `__cause__` に持つ。
    プロンプトは `LangfusePromptError`、スキルは `LangfuseSkillError`）か、本文が空
    （空白だけ）のとき。どちらにもフォールバックはない。

    Attributes:
        prompt_name: 使えなかったものの名前（Prompts のプロンプト名か、スキル名。どちらも
            Langfuse 上の名前と同じ）
        reason: 使えなかった理由（本文が空・取得の失敗）
    """

    def __init__(self, prompt_name: str, *, reason: str = "本文が空です"):
        super().__init__(f"プロンプト「{prompt_name}」を使えません（{reason}）")
        self.prompt_name = prompt_name
        self.reason = reason
