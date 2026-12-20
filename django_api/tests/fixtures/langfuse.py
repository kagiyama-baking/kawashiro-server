"""Langfuse のプロンプトとスキルの取得の代役."""

import datetime as dt
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from langfuse.api import LangfuseAPI, NotFoundError, SkillFile, SkillVersion
from langfuse.model import Prompt_Text, TextPromptClient

# 代役のスキルの説明（SKILL.md の frontmatter と、SkillVersion の description に入れる）
FAKE_SKILL_DESCRIPTION = "代役のスキルの説明"
# SKILL.md の frontmatter の description の行（代役が SkillVersion の description に写す）
_DESCRIPTION_LINE = re.compile(r"^description:[ \t]*(.*)$", re.MULTILINE)
# 本物の Langfuse（4.95.0）が、スキルの版が見つからないとき（404）に返す本文
SKILL_NOT_FOUND_BODY = {
    "message": "Skill version not found",
    "error": "LangfuseNotFoundError",
}
# 本物の Langfuse（4.95.0）に確認用のスキルを作り、`GET /api/public/skills/<名前>` に
# `label=latest`・`includeContent=true` を付けて取った応答（ID は伏せた。内容は合成したもの）
_RECORDED_SKILL_VERSION = Path(__file__).with_name("langfuse_skill_version.json")


def recorded_skill_version() -> dict[str, Any]:
    """本物の Langfuse から取ったスキルの版の応答（JSON そのまま）を返す."""
    return json.loads(_RECORDED_SKILL_VERSION.read_text())


def skill_md(description: str, body: str, *, name: str = "skill") -> str:
    """frontmatter（name と description）つきの SKILL.md の内容を作る.

    代役（`langfuse_skills`）に入れると、説明がこの description のスキルになる。
    """
    return f"---\nname: {name}\ndescription: {description}\n---\n\n{body}"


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
                content_type="text/plain",
                content_length=len((content or "").encode()),
                content=content,
            )
            for index, (path, content) in enumerate(files.items())
        ],
    )


class _FakeSkillsApi:
    """`api.skills.get` だけを持つ代役（入れたスキルだけを返す）.

    Attributes:
        calls: 受けた呼び出しの引数（呼ばれた順）
    """

    def __init__(self, owner: "FakeLangfuse"):
        self._owner = owner
        self.calls: list[dict[str, Any]] = []

    def get(
        self,
        skill_name: str,
        *,
        version: int | None = None,
        label: str | None = None,
        include_content: bool | None = None,
        request_options: dict[str, Any] | None = None,
    ) -> SkillVersion:
        """SDK と同じスキルの版を返す（ない名前・ラベルは SDK と同じ例外）.

        引数は SDK の `api.skills.get` と同じ。ラベルを省くと、実物と同じく `production` を
        引く。版の番号での取得には対応しない。入れた本文は、`---` で始まればそのまま
        SKILL.md の内容にし（説明は frontmatter の description の行をそのまま読む。なければ空。
        実物は YAML として解釈するので、引用符や複数行で書いた説明は実物と違う値になる）、
        そうでなければ frontmatter（name と代役の description）を前に付ける。付属ファイルも
        1 つ持たせる。版の番号は `FakeLangfuse.skill_versions` に入れたもの（なければ 1）。
        """
        self.calls.append(
            {
                "skill_name": skill_name,
                "version": version,
                "label": label,
                "include_content": include_content,
                "request_options": request_options,
            }
        )
        self._owner.raise_if_unreachable()
        if version is not None:
            raise NotImplementedError("代役は、版の番号での取得に対応していません")
        label = "production" if label is None else label
        try:
            body = self._owner.skills[(skill_name, label)]
        except KeyError:
            raise NotFoundError(body=SKILL_NOT_FOUND_BODY) from None
        if body.startswith("---"):
            content = body
            found = _DESCRIPTION_LINE.search(body)
            description = found.group(1).strip() if found else ""
        else:
            content = skill_md(FAKE_SKILL_DESCRIPTION, body, name=skill_name)
            description = FAKE_SKILL_DESCRIPTION
        # 実物と同じく、ファイルはパスの順に並ぶ
        files = {"SKILL.md": content, "references/notes.md": "付属ファイル"}
        if not include_content:
            files = dict.fromkeys(files)
        return skill_version(
            skill_name,
            files,
            label=label,
            description=description,
            version=self._owner.skill_versions.get((skill_name, label), 1),
        )


class _FakeApi:
    """`api.skills` だけを持つ代役."""

    def __init__(self, owner: "FakeLangfuse"):
        self.skills = _FakeSkillsApi(owner)


class _FakeObservation:
    """`start_observation` が返す観測の代役（閉じるだけ）."""

    def end(self) -> None:
        """観測を閉じる（何もしない）."""


class FakeLangfuse:
    """`get_prompt`・`api.skills.get`・`start_observation` を持つ Langfuse のクライアントの代役.

    SDK の応答の解釈は通らない。送る内容や応答の解釈を確かめるテストでは `LangfuseHttp` を使う。

    Attributes:
        prompts: `(プロンプト名, ラベル) → 本文`。入れたプロンプトだけを返す
        skills: `(スキル名, ラベル) → SKILL.md の本文`。入れたスキルだけを返す
        skill_versions: `(スキル名, ラベル) → 版の番号`。入れていないスキルの版は 1
        unreachable: True にすると、取得が Langfuse に届かないときの例外になる
        observations: `start_observation` で作られた観測の引数（作られた順）
    """

    def __init__(
        self,
        prompts: dict[tuple[str, str], str] | None = None,
        skills: dict[tuple[str, str], str] | None = None,
    ):
        self.prompts = {} if prompts is None else prompts
        self.skills = {} if skills is None else skills
        self.skill_versions: dict[tuple[str, str], int] = {}
        self.unreachable = False
        self.observations: list[dict[str, Any]] = []
        self.api = _FakeApi(self)

    def raise_if_unreachable(self) -> None:
        """届かない状態なら、SDK と同じく httpx の接続の例外を出す."""
        if self.unreachable:
            raise httpx.ConnectError("Langfuse に届きません")

    def start_observation(self, **fields: Any) -> _FakeObservation:
        """観測を作る代わりに、引数を `observations` に貯める（スキルの読み込みの記録など）."""
        self.observations.append(fields)
        return _FakeObservation()

    def get_prompt(
        self, name: str, *, label: str = "production", **_options
    ) -> TextPromptClient:
        """SDK と同じ Text 型のプロンプトを返す（ない名前・ラベルは SDK と同じ例外）."""
        self.raise_if_unreachable()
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


class LangfuseHttp:
    """Langfuse の HTTP 層だけの代役（SDK の `api` クライアントは実物を通す）.

    `get_client()` の戻り値の代わりに使う。SDK が送る内容・応答の解釈・SDK の再試行を
    確かめられる。

    Attributes:
        requests: SDK が送ったリクエスト（送った順）
        respond: リクエストを受けて応答を返す関数（例外を出すと、届かないときの再現になる）。
            既定は、スキルの版が見つからないときの 404
        api: SDK の実物の `api` クライアント（通信だけがこの代役へ向く）
    """

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.respond: Callable[[httpx.Request], httpx.Response] = (
            lambda _request: httpx.Response(404, json=SKILL_NOT_FOUND_BODY)
        )
        self.api = LangfuseAPI(
            base_url="https://langfuse.test",
            username="pk-test",
            password="sk-test",
            httpx_client=httpx.Client(transport=httpx.MockTransport(self._handle)),
        )

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.respond(request)
