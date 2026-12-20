"""スキル（AgentSkill を実行ごとの遅延 capability にする）のテスト.

Langfuse は代役（`langfuse_skills`。conftest）にし、スキルの説明と本文は (スキル名, ラベル) で
入れた SKILL.md のものを返させる（`fetch_skill` は本物のまま通し、呼び出しだけを記録する）。
モデルは台本（`ScriptedLLM`）で差し替え、本番のプロファイルで `run_agent_sync` を通す。
天気の地域は空にするので、ツールも外へ出ない。
"""

import logging
from collections.abc import Sequence
from unittest.mock import patch

import pytest
from pydantic_ai import AgentRunResult
from pydantic_ai.capabilities import AbstractCapability, Capability
from pydantic_ai.messages import (
    LoadCapabilityReturnPart,
    ModelMessage,
    ModelRequestPart,
    ModelResponse,
    ModelResponsePart,
    ToolReturnPart,
)

from features.companion.agent import COMPANION_AGENT, CompanionDeps
from features.companion.skills import (
    build_skill_capabilities,
    loaded_skill,
    loaded_skills,
    resolve_available_skills,
    skill_instructions,
)
from integrations.langfuse.client import LangfuseSkill, fetch_skill
from integrations.llm.exceptions import LLMOutputError
from integrations.llm.runtime import _LITELLM_PROFILE, run_agent_sync
from tests.fixtures.factories import AgentSkillFactory
from tests.fixtures.langfuse import skill_md
from tests.fixtures.llm import (
    RecordedRequest,
    ScriptedLLM,
    load_capability,
    make_llm_settings,
    tool_call,
)

SKILLS_LOGGER = "features.companion.skills"
SYSTEM_PROMPT = "システムプロンプト"
MORNING_BODY = "天気と今日の予定に触れて、朝のあいさつをする"
NIGHT_BODY = "明日の天気に触れて、おやすみのあいさつをする"
# スキルの本文を置く Langfuse のプロンプト名（スキル名そのもの）
MORNING_SKILL = "good-morning"
NIGHT_SKILL = "good-night"
MORNING_DESCRIPTION = "朝のあいさつ（「おはよう」など）"
NIGHT_DESCRIPTION = "夜のあいさつ（「おやすみ」など）"
EMPTY_TEXTS = ["", " \n\t "]


def _run(
    llm: ScriptedLLM, capabilities: Sequence[AbstractCapability[CompanionDeps]]
) -> AgentRunResult:
    """台本のモデルで COMPANION_AGENT を 1 回実行する（システムプロンプトは実行の指示で渡す）."""
    with COMPANION_AGENT.override(model=llm.model):
        return run_agent_sync(
            COMPANION_AGENT,
            make_llm_settings("companion"),
            user_prompt="おはよう",
            instructions=SYSTEM_PROMPT,
            deps=CompanionDeps(area_code=""),
            capabilities=capabilities,
        )


def _scripted(*script: str | ModelResponse) -> ScriptedLLM:
    """本番のプロファイルで応答する台本（読み込んだ本文が会話途中の system で届く）."""
    return ScriptedLLM(*script, profile=_LITELLM_PROFILE)


def _catalog_entries(request: RecordedRequest) -> list[str]:
    """system に載ったスキルの一覧（カタログ）の項目行（`- 名前: 説明`）を順に返す.

    見出しと `<context>` の囲みは PydanticAI の定型文なので、ここでは見ない。
    """
    (catalog,) = [text for text in request.system_prompts if "load_capability" in text]
    return [line for line in catalog.splitlines() if line.startswith("- ")]


def _has_in_system(request: RecordedRequest, text: str) -> bool:
    """`text` がリクエストの system のどれかに入っているか."""
    return any(text in prompt for prompt in request.system_prompts)


def _sent(request: RecordedRequest) -> str:
    """リクエストで受け取ったもの全部（会話・指示・ツール定義）を 1 つの文字列にする."""
    return repr(request)


@pytest.fixture
def fetches():
    """スキルの取得を（スキル名, ラベル）の順で記録する."""
    calls: list[tuple[str, str]] = []

    def record(name, *, label):
        calls.append((name, label))
        return fetch_skill(name, label=label)

    with patch("integrations.llm.skills.fetch_skill", side_effect=record):
        yield calls


@pytest.fixture
def skills(langfuse_skills):
    """名前順と逆に並べたスキル 2 件（おやすみ → おはよう。SKILL.md は staging に置く）.

    DB の説明は Langfuse の説明と違うものにしておく（一覧には Langfuse の説明が載る）。
    """
    langfuse_skills[(NIGHT_SKILL, "staging")] = skill_md(NIGHT_DESCRIPTION, NIGHT_BODY)
    langfuse_skills[(MORNING_SKILL, "staging")] = skill_md(
        MORNING_DESCRIPTION, MORNING_BODY
    )
    return [
        AgentSkillFactory.build(name="good-night", description="DB の説明（夜）"),
        AgentSkillFactory.build(name="good-morning", description="DB の説明（朝）"),
    ]


@pytest.fixture
def morning_run(skills):
    """おはようのスキルを読み込んでから答える実行の、台本（受け取った内容）と結果."""
    llm = _scripted(load_capability("good-morning"), "おはよう！")
    result = _run(llm, build_skill_capabilities(resolve_available_skills(skills)))
    return llm, result


@pytest.mark.unit
def test_skill_instructions_puts_body_of_resolved_skill_under_heading():
    """取得済みのスキルの本文を、見出しの下に置く（取得はしない）."""
    night = LangfuseSkill(
        name="good-night", version=2, description=NIGHT_DESCRIPTION, body=NIGHT_BODY
    )

    heading, blank, body = skill_instructions(night).split("\n")

    assert heading.startswith("# ")
    assert blank == ""
    assert body == NIGHT_BODY


@pytest.mark.unit
def test_build_skill_capabilities_without_skills_returns_empty_list():
    """スキルがなければ capability を作らない（一覧も load_capability も出ない）."""
    assert build_skill_capabilities([]) == []


@pytest.mark.unit
class TestBuildSkillCapabilities:
    """スキルの capability を実際の実行に渡したときの振る舞い."""

    def test_skill_capabilities_before_load_list_names_and_descriptions_in_given_order(
        self, morning_run
    ):
        """読み込む前の system には、スキル名と Langfuse の説明の一覧が渡した順で載る.

        説明は SKILL.md の frontmatter のもので、DB の説明は使わない。
        """
        llm, _ = morning_run

        assert _catalog_entries(llm.requests[0]) == [
            f"- good-night: {NIGHT_DESCRIPTION}",
            f"- good-morning: {MORNING_DESCRIPTION}",
        ]

    def test_skill_capabilities_before_load_offer_load_capability_without_bodies(
        self, morning_run
    ):
        """読み込む前は load_capability を出し、どのスキルの本文もリクエストに入れない."""
        llm, _ = morning_run
        first = llm.requests[0]

        assert "load_capability" in {tool.name for tool in first.function_tools}
        assert MORNING_BODY not in _sent(first)
        assert NIGHT_BODY not in _sent(first)

    def test_skill_capabilities_after_load_send_only_loaded_body_as_system(
        self, morning_run
    ):
        """読み込むと、次のリクエストの system にそのスキルの本文だけが入る（発話には混ざらない）."""
        llm, _ = morning_run
        second = llm.requests[1]

        assert _has_in_system(second, MORNING_BODY)
        assert all(MORNING_BODY not in text for _, text in second.conversation)
        assert NIGHT_BODY not in _sent(second)

    def test_skill_capabilities_after_load_return_final_output(self, morning_run):
        """読み込んだ後の応答を出力として返す."""
        llm, result = morning_run

        assert len(llm.requests) == 2
        assert result.output == "おはよう！"

    def test_resolve_available_skills_fetches_each_skill_once_with_its_label(
        self, skills, fetches
    ):
        """スキルは実行の前に、スキルごとに 1 回、そのスキルのラベルで取る.

        読み込んだ後はリクエストのたびに本文を送るが、実行の途中では取りに行かない。
        """
        capabilities = build_skill_capabilities(resolve_available_skills(skills))
        assert fetches == [(NIGHT_SKILL, "staging"), (MORNING_SKILL, "staging")]
        llm = _scripted(
            load_capability("good-morning"),
            tool_call("get_weather"),
            tool_call("get_weather", day=1),
            "おはよう！",
        )

        _run(llm, capabilities)

        after_load = llm.requests[1:]
        assert len(after_load) == 3
        assert all(_has_in_system(request, MORNING_BODY) for request in after_load)
        assert len(fetches) == 2

    @pytest.mark.parametrize(
        "body", [*EMPTY_TEXTS, None], ids=["empty", "whitespace", "unregistered"]
    )
    def test_resolve_available_skills_skips_unavailable_skill_with_error_log(
        self, skills, langfuse_skills, caplog, body
    ):
        """取れないか本文が空のスキルは、error ログを出して一覧から外し、残りで続ける."""
        if body is None:
            del langfuse_skills[(NIGHT_SKILL, "staging")]
        else:
            langfuse_skills[(NIGHT_SKILL, "staging")] = body
        llm = _scripted("こんにちは")

        with caplog.at_level(logging.ERROR, logger=SKILLS_LOGGER):
            available = resolve_available_skills(skills)
        _run(llm, build_skill_capabilities(available))

        assert [skill.name for skill in available] == [MORNING_SKILL]

        assert _catalog_entries(llm.requests[0]) == [
            f"- good-morning: {MORNING_DESCRIPTION}"
        ]
        assert [record.levelname for record in caplog.records] == ["ERROR"]
        assert NIGHT_SKILL in caplog.text

    def test_resolve_available_skills_with_no_available_skill_returns_empty_list(
        self, caplog
    ):
        """どのスキルも取れなければ、使えるスキルはない（一覧も load_capability も出ない）."""
        skills = [AgentSkillFactory.build(name="good-morning")]

        with caplog.at_level(logging.ERROR, logger=SKILLS_LOGGER):
            assert resolve_available_skills(skills) == []

    def test_resolve_available_skills_returns_langfuse_versions_in_given_order(
        self, skills, fake_langfuse
    ):
        """使えるスキルは、Langfuse から取った版（名前・版・説明・本文）を渡した順で返す."""
        fake_langfuse.skill_versions[(MORNING_SKILL, "staging")] = 3

        assert resolve_available_skills(skills) == [
            LangfuseSkill(
                name="good-night",
                version=1,
                description=NIGHT_DESCRIPTION,
                body=NIGHT_BODY,
            ),
            LangfuseSkill(
                name="good-morning",
                version=3,
                description=MORNING_DESCRIPTION,
                body=MORNING_BODY,
            ),
        ]

    def test_loaded_skill_with_skill_capabilities_returns_loaded_skill_name(
        self, morning_run
    ):
        """スキルの capability を渡した実行の履歴から、読み込んだスキル名を返す."""
        _, result = morning_run

        assert loaded_skill(result.all_messages()) == "good-morning"


def _deferred(capability_id: str) -> Capability[CompanionDeps]:
    """本文が固定の遅延 capability（DB を使わないスキルの代わり）."""
    return Capability(
        id=capability_id,
        description=f"{capability_id} のときに使う",
        instructions=f"{capability_id} の本文",
        defer_loading=True,
    )


def _history(*script: str | ModelResponse) -> list[ModelMessage]:
    """スキル 2 件（good-morning / good-night）を渡して台本どおりに実行した履歴."""
    result = _run(
        _scripted(*script), [_deferred("good-morning"), _deferred("good-night")]
    )
    return result.all_messages()


def _parts(
    messages: Sequence[ModelMessage],
) -> list[ModelRequestPart | ModelResponsePart]:
    """履歴のパートを順に並べる."""
    return [part for message in messages for part in message.parts]


@pytest.mark.unit
class TestLoadedSkill:
    """loaded_skill（最初に読み込みに成功したスキル）."""

    def test_loaded_skill_after_successful_load_returns_its_name(self):
        """読み込みに成功したスキルの名前を返す."""
        messages = _history(load_capability("good-morning"), "おはよう！")

        assert loaded_skill(messages) == "good-morning"

    def test_loaded_skill_without_load_returns_none(self):
        """どのスキルも読み込まなければ None."""
        assert loaded_skill(_history("こんにちは")) is None

    def test_loaded_skill_with_unknown_name_only_returns_none(self):
        """不明な名前の読み込みは失敗なので数えない."""
        assert loaded_skill(_history(load_capability("good-evening"), "結論")) is None

    def test_loaded_skill_after_unknown_name_returns_later_successful_load(self):
        """不明な名前の読み込みは数えず、その後に成功した読み込みを返す.

        PydanticAI 2.64.0 では、不明な名前でも呼び出しは `LoadCapabilityCallPart` になるが、
        戻り値は再試行を求める普通の `ToolReturnPart`（outcome="retried"）のまま。
        """
        messages = _history(
            load_capability("good-evening"), load_capability("good-morning"), "結論"
        )

        retried = [
            (type(part), part.tool_name)
            for part in _parts(messages)
            if isinstance(part, ToolReturnPart) and part.outcome == "retried"
        ]
        assert retried == [(ToolReturnPart, "load_capability")]
        assert loaded_skill(messages) == "good-morning"

    def test_loaded_skill_with_two_successful_loads_returns_first(self):
        """2 つ読み込んだら、最初に読み込んだスキルを返す."""
        messages = _history(
            load_capability("good-night"), load_capability("good-morning"), "結論"
        )

        loads = [
            part
            for part in _parts(messages)
            if isinstance(part, LoadCapabilityReturnPart)
        ]
        assert len(loads) == 2
        assert loaded_skill(messages) == "good-night"


@pytest.mark.unit
class TestLoadedSkills:
    """loaded_skills（読み込みに成功したスキルを、読み込んだ順にすべて返す）."""

    def test_loaded_skills_with_two_successful_loads_returns_both_in_order(self):
        """2 つ読み込んだら、読み込んだ順に両方を返す."""
        messages = _history(
            load_capability("good-night"), load_capability("good-morning"), "結論"
        )

        assert loaded_skills(messages) == ["good-night", "good-morning"]

    def test_loaded_skills_without_load_returns_empty_list(self):
        """どのスキルも読み込まなければ空."""
        assert loaded_skills(_history("こんにちは")) == []

    def test_loaded_skills_leaves_out_failed_load(self):
        """不明な名前の読み込みは失敗なので入れない."""
        messages = _history(
            load_capability("good-evening"), load_capability("good-morning"), "結論"
        )

        assert loaded_skills(messages) == ["good-morning"]


@pytest.mark.unit
def test_skill_load_failing_twice_in_a_row_fails_run_with_llm_output_error():
    """読み込みに続けて 2 回失敗すると実行が失敗する（再試行は PydanticAI の既定で 1 回まで）."""
    with pytest.raises(LLMOutputError, match="load_capability"):
        _history(
            load_capability("good-evening"), load_capability("good-afternoon"), "結論"
        )
