"""integrations.langfuse.client のテスト."""

import logging
import sys
from unittest.mock import MagicMock, patch

import httpx
import pytest

from integrations.langfuse.client import (
    SKILL_CACHE_TTL_SECONDS,
    LangfuseSkill,
    fetch_skill,
    fetch_text_prompt,
    langfuse_session,
    langfuse_skill_usage,
)
from integrations.langfuse.exceptions import LangfusePromptError, LangfuseSkillError
from tests.fixtures.langfuse import (
    FAKE_SKILL_DESCRIPTION,
    recorded_skill_version,
    skill_version,
)

CLIENT_LOGGER = "integrations.langfuse.client"
SESSION_ID = "companion/2026-11-07"


def _text_prompt(body):
    """SDK が返すのと同じ Text 型プロンプト（実物）を作る."""
    from langfuse.model import Prompt_Text, TextPromptClient

    return TextPromptClient(
        Prompt_Text(
            name="skill-greeting",
            prompt=body,
            version=1,
            config={},
            labels=["staging"],
            tags=[],
            type="text",
        )
    )


def _chat_prompt():
    """SDK が返すのと同じ Chat 型プロンプト（実物）を作る."""
    from langfuse.model import ChatPromptClient, Prompt_Chat

    return ChatPromptClient(
        Prompt_Chat(
            name="skill-greeting",
            prompt=[{"role": "system", "content": "本文"}],
            version=1,
            config={},
            labels=["staging"],
            tags=[],
            type="chat",
        )
    )


@pytest.mark.unit
class TestFetchTextPrompt:
    """fetch_text_prompt のテスト（fallback を持たない取得経路）."""

    @patch("langfuse.get_client")
    def test_fetch_text_prompt_with_text_prompt_returns_body(self, mock_get_client):
        """Text 型プロンプトが取れたら本文を返す."""
        mock_get_client.return_value.get_prompt.return_value = _text_prompt("本文")

        assert fetch_text_prompt("skill-greeting", label="staging") == "本文"

    @patch("langfuse.get_client")
    def test_fetch_text_prompt_passes_only_name_and_label_to_sdk(self, mock_get_client):
        """SDK には名前とラベルだけを渡す（fallback を渡さない）."""
        mock_client = mock_get_client.return_value
        mock_client.get_prompt.return_value = _text_prompt("本文")

        fetch_text_prompt("skill-greeting", label="staging")

        mock_client.get_prompt.assert_called_once_with(
            "skill-greeting", label="staging"
        )

    @patch("langfuse.get_client")
    def test_fetch_text_prompt_with_placeholders_returns_them_unexpanded(
        self, mock_get_client
    ):
        """本文の `{{x}}` は展開も書き換えもせずに残す."""
        body = "{{name}} さん、{{ topic }} について"
        mock_get_client.return_value.get_prompt.return_value = _text_prompt(body)

        assert fetch_text_prompt("skill-greeting", label="staging") == body

    def test_fetch_text_prompt_with_variables_returns_body_with_them_expanded(
        self, langfuse_prompts
    ):
        """変数を渡すと、本文の `{{x}}` を SDK の compile で展開した本文を返す（値は str にする）."""
        langfuse_prompts[("hn-agent-detective-user", "production")] = (
            "タイトル: {{title}}\n{{ score_info }}（{{count}} 件）"
        )

        text = fetch_text_prompt(
            "hn-agent-detective-user",
            label="production",
            variables={"title": "記事", "score_info": "スコア: 200", "count": 3},
        )

        assert text == "タイトル: 記事\nスコア: 200（3 件）"

    def test_fetch_text_prompt_with_variables_keeps_unknown_placeholders(
        self, langfuse_prompts
    ):
        """渡していない変数の `{{x}}` は展開せずに残す."""
        langfuse_prompts[("greeting", "staging")] = "{{name}} さん、{{unknown}}"

        text = fetch_text_prompt(
            "greeting", label="staging", variables={"name": "ひな"}
        )

        assert text == "ひな さん、{{unknown}}"

    def test_fetch_text_prompt_with_variables_none_returns_body_unexpanded(
        self, langfuse_prompts
    ):
        """変数が None（既定）なら展開しない（`{{x}}` もそのまま返す）."""
        langfuse_prompts[("greeting", "staging")] = "{{name}} さん"

        assert (
            fetch_text_prompt("greeting", label="staging", variables=None)
            == "{{name}} さん"
        )

    @patch("langfuse.get_client")
    def test_fetch_text_prompt_when_get_client_fails_raises_prompt_error(
        self, mock_get_client
    ):
        """クライアントを用意できないときは LangfusePromptError にする."""
        mock_get_client.side_effect = RuntimeError("connection failed")

        with pytest.raises(LangfusePromptError):
            fetch_text_prompt("skill-greeting", label="staging")

    @patch("langfuse.get_client")
    def test_fetch_text_prompt_when_get_prompt_fails_raises_prompt_error(
        self, mock_get_client
    ):
        """未登録・接続失敗などで取れないときは LangfusePromptError にする."""
        mock_get_client.return_value.get_prompt.side_effect = Exception(
            "Prompt not found"
        )

        with pytest.raises(LangfusePromptError):
            fetch_text_prompt("skill-greeting", label="staging")

    @patch("langfuse.get_client")
    def test_fetch_text_prompt_with_chat_prompt_raises_prompt_error(
        self, mock_get_client
    ):
        """Chat 型プロンプトは本文が 1 つの文字列でないので LangfusePromptError にする."""
        mock_get_client.return_value.get_prompt.return_value = _chat_prompt()

        with pytest.raises(LangfusePromptError):
            fetch_text_prompt("skill-greeting", label="staging")

    def test_fetch_text_prompt_without_langfuse_installed_raises_prompt_error(
        self, monkeypatch
    ):
        """langfuse を import できないときも LangfusePromptError にする."""
        monkeypatch.setitem(sys.modules, "langfuse", None)

        with pytest.raises(LangfusePromptError):
            fetch_text_prompt("skill-greeting", label="staging")

    @patch("langfuse.get_client")
    def test_fetch_text_prompt_on_failure_chains_original_error(self, mock_get_client):
        """元の例外を __cause__ に残し、呼び出し側が理由を記録できるようにする."""
        error = Exception("Prompt not found")
        mock_get_client.return_value.get_prompt.side_effect = error

        with pytest.raises(LangfusePromptError) as exc_info:
            fetch_text_prompt("skill-greeting", label="staging")

        assert exc_info.value.__cause__ is error

    @pytest.mark.parametrize(
        "get_prompt",
        [
            pytest.param(
                MagicMock(side_effect=Exception("Prompt not found")),
                id="fetch-error",
            ),
            pytest.param(MagicMock(return_value=_chat_prompt()), id="chat-prompt"),
        ],
    )
    @patch("langfuse.get_client")
    def test_fetch_text_prompt_on_failure_logs_warning_with_name_and_label(
        self, mock_get_client, get_prompt, caplog
    ):
        """失敗したらプロンプト名とラベルを WARNING で残す."""
        mock_get_client.return_value.get_prompt = get_prompt

        with pytest.raises(LangfusePromptError):
            fetch_text_prompt("skill-greeting", label="staging")

        [record] = [
            r for r in caplog.records if r.name == "integrations.langfuse.client"
        ]
        assert record.levelno == logging.WARNING
        assert "skill-greeting" in record.getMessage()
        assert "staging" in record.getMessage()


def _client_warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    """integrations.langfuse.client が出した WARNING のメッセージを返す."""
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == CLIENT_LOGGER and record.levelno == logging.WARNING
    ]


@pytest.mark.unit
class TestLangfuseSession:
    """langfuse_session のテスト（実物を使うもの以外は Langfuse の属性の伝播を差し替える）."""

    @pytest.fixture
    def propagate_attributes(self):
        """Langfuse の属性の伝播（`langfuse.propagate_attributes`）を差し替える."""
        with patch("langfuse.propagate_attributes") as mocked:
            yield mocked

    def test_langfuse_session_with_session_id_propagates_it_only_while_body_runs(
        self, propagate_attributes
    ):
        """セッション ID の伝播を始めてから本処理を実行し、抜けるときに解除する."""
        context = propagate_attributes.return_value

        with langfuse_session(SESSION_ID):
            propagate_attributes.assert_called_once_with(session_id=SESSION_ID)
            context.__enter__.assert_called_once_with()
            context.__exit__.assert_not_called()

        context.__exit__.assert_called_once()

    @pytest.mark.parametrize("session_id", [None, ""])
    def test_langfuse_session_without_session_id_runs_body_without_propagation(
        self, propagate_attributes, session_id
    ):
        """セッション ID がなければ（None・空文字）伝播を始めず、本処理だけを実行する."""
        body = MagicMock()

        with langfuse_session(session_id):
            body()

        body.assert_called_once_with()
        propagate_attributes.assert_not_called()

    def test_langfuse_session_when_propagation_cannot_start_warns_and_runs_body(
        self, propagate_attributes, caplog
    ):
        """伝播を始められなくても warning を出すだけで本処理を実行する（解除もしない）."""
        propagate_attributes.return_value.__enter__.side_effect = RuntimeError("boom")
        body = MagicMock()

        with langfuse_session(SESSION_ID):
            body()

        body.assert_called_once_with()
        propagate_attributes.return_value.__exit__.assert_not_called()
        assert _client_warnings(caplog) == ["Langfuse session_id 設定失敗: boom"]

    def test_langfuse_session_without_langfuse_installed_warns_and_runs_body(
        self, monkeypatch, caplog
    ):
        """langfuse を import できなくても warning を出すだけで本処理を実行する."""
        monkeypatch.setitem(sys.modules, "langfuse", None)
        body = MagicMock()

        with langfuse_session(SESSION_ID):
            body()

        body.assert_called_once_with()
        [message] = _client_warnings(caplog)
        assert message.startswith("Langfuse session_id 設定失敗: ")

    def test_langfuse_session_when_release_fails_only_warns(
        self, propagate_attributes, caplog
    ):
        """伝播を解除できなくても warning を出すだけで、例外にしない."""
        propagate_attributes.return_value.__exit__.side_effect = RuntimeError("boom")
        body = MagicMock()

        with langfuse_session(SESSION_ID):
            body()

        body.assert_called_once_with()
        assert _client_warnings(caplog) == ["Langfuse session_id 解除失敗: boom"]

    def test_langfuse_session_when_body_raises_releases_propagation_and_reraises(
        self, propagate_attributes
    ):
        """本処理の例外はそのまま送出し、伝播は解除する."""
        with (
            pytest.raises(ValueError, match="本処理の失敗"),
            langfuse_session(SESSION_ID),
        ):
            raise ValueError("本処理の失敗")

        propagate_attributes.return_value.__exit__.assert_called_once()

    def test_langfuse_session_with_real_sdk_enters_and_releases_without_warning(
        self, caplog
    ):
        """実物の propagate_attributes でも、warning を出さずに入って抜けられる."""
        body = MagicMock()

        with langfuse_session(SESSION_ID):
            body()

        body.assert_called_once_with()
        assert _client_warnings(caplog) == []


MORNING = LangfuseSkill(
    name="good-morning", version=3, description="朝のあいさつ", body="朝の手順"
)
NIGHT = LangfuseSkill(
    name="good-night", version=1, description="夜のあいさつ", body="夜の手順"
)


@pytest.mark.unit
class TestLangfuseSkillUsage:
    """langfuse_skill_usage のテスト（実物を使うもの以外は Langfuse の属性の伝播を差し替える）."""

    @pytest.fixture
    def propagate_attributes(self):
        """Langfuse の属性の伝播（`langfuse.propagate_attributes`）を差し替える."""
        with patch("langfuse.propagate_attributes") as mocked:
            yield mocked

    def test_langfuse_skill_usage_propagates_names_and_versions_only_while_body_runs(
        self, propagate_attributes
    ):
        """使えるスキルの名前と版を伝えてから本処理を実行し、抜けるときに解除する."""
        context = propagate_attributes.return_value

        with langfuse_skill_usage([MORNING, NIGHT]):
            propagate_attributes.assert_called_once_with(
                skills_available=[
                    {"name": "good-morning", "version": 3},
                    {"name": "good-night", "version": 1},
                ]
            )
            context.__enter__.assert_called_once_with()
            context.__exit__.assert_not_called()

        context.__exit__.assert_called_once()

    def test_langfuse_skill_usage_without_skills_runs_body_without_propagation(
        self, propagate_attributes
    ):
        """使えるスキルがなければ伝播を始めず、本処理だけを実行する（空の一覧は送らない）."""
        body = MagicMock()

        with langfuse_skill_usage([]):
            body()

        body.assert_called_once_with()
        propagate_attributes.assert_not_called()

    def test_langfuse_skill_usage_when_propagation_cannot_start_warns_and_runs_body(
        self, propagate_attributes, caplog
    ):
        """伝播を始められなくても warning を出すだけで本処理を実行する（解除もしない）."""
        propagate_attributes.return_value.__enter__.side_effect = RuntimeError("boom")
        body = MagicMock()

        with langfuse_skill_usage([MORNING]):
            body()

        body.assert_called_once_with()
        propagate_attributes.return_value.__exit__.assert_not_called()
        assert _client_warnings(caplog) == ["Langfuse skills_available 設定失敗: boom"]

    def test_langfuse_skill_usage_when_release_fails_only_warns(
        self, propagate_attributes, caplog
    ):
        """伝播を解除できなくても warning を出すだけで、例外にしない."""
        propagate_attributes.return_value.__exit__.side_effect = RuntimeError("boom")
        body = MagicMock()

        with langfuse_skill_usage([MORNING]):
            body()

        body.assert_called_once_with()
        assert _client_warnings(caplog) == ["Langfuse skills_available 解除失敗: boom"]

    def test_langfuse_skill_usage_when_body_raises_releases_propagation_and_reraises(
        self, propagate_attributes
    ):
        """本処理の例外はそのまま送出し、伝播は解除する."""
        with (
            pytest.raises(ValueError, match="本処理の失敗"),
            langfuse_skill_usage([MORNING]),
        ):
            raise ValueError("本処理の失敗")

        propagate_attributes.return_value.__exit__.assert_called_once()

    def test_langfuse_skill_usage_with_real_sdk_logs_no_warning_of_its_own(
        self, caplog
    ):
        """実物の propagate_attributes でも、このモジュールの warning を出さずに入って抜けられる."""
        body = MagicMock()

        with langfuse_skill_usage([MORNING, NIGHT]):
            body()

        body.assert_called_once_with()
        assert _client_warnings(caplog) == []


@pytest.mark.unit
class TestSkillUsageRecordLoad:
    """langfuse_skill_usage が返す記録用のオブジェクトの record_load のテスト."""

    def test_record_load_records_finished_tool_observation_named_load_skill(
        self, fake_langfuse
    ):
        """Langfuse が読み込みと数える名前（loadSkill）のツールの観測を、スキル名を入力にして作る.

        出力には名前と版だけを入れる（本文は生成の入力に入っているので、ここには入れない）。
        """
        with langfuse_skill_usage([MORNING, NIGHT]) as usage:
            usage.record_load(MORNING)

        assert fake_langfuse.observations == [
            {
                "name": "loadSkill",
                "as_type": "tool",
                "input": {"name": "good-morning"},
                "output": {"name": "good-morning", "version": 3},
            }
        ]

    @patch("langfuse.get_client")
    def test_record_load_ends_observation_it_started(self, mock_get_client):
        """作った観測は、その場で閉じる."""
        with langfuse_skill_usage([MORNING]) as usage:
            usage.record_load(MORNING)

        observation = mock_get_client.return_value.start_observation.return_value
        observation.end.assert_called_once_with()

    @patch("langfuse.get_client")
    def test_record_load_when_langfuse_fails_only_warns(self, mock_get_client, caplog):
        """記録に失敗しても warning を出すだけで、例外にしない."""
        mock_get_client.return_value.start_observation.side_effect = RuntimeError(
            "boom"
        )

        with langfuse_skill_usage([MORNING]) as usage:
            usage.record_load(MORNING)

        assert _client_warnings(caplog) == [
            "Langfuse にスキルの読み込みを記録できませんでした: good-morning (boom)"
        ]

    def test_record_load_without_langfuse_installed_only_warns(
        self, monkeypatch, caplog
    ):
        """langfuse を import できなくても warning を出すだけで、例外にしない."""
        monkeypatch.setitem(sys.modules, "langfuse", None)

        with langfuse_skill_usage([MORNING]) as usage:
            usage.record_load(MORNING)

        assert [message.split(":")[0] for message in _client_warnings(caplog)] == [
            "Langfuse skills_available 設定失敗",
            "Langfuse にスキルの読み込みを記録できませんでした",
        ]

    def test_record_load_with_real_sdk_logs_no_warning_of_its_own(self, caplog):
        """実物の SDK でも、このモジュールの warning を出さずに記録できる."""
        with langfuse_skill_usage([MORNING]) as usage:
            usage.record_load(MORNING)

        assert _client_warnings(caplog) == []


SKILL_BODY = "天気と今日の予定に触れて、朝のあいさつをする"


@pytest.fixture
def clock():
    """`fetch_skill` が読む時計（秒）を止め、テストから進められるようにする."""
    with patch("integrations.langfuse.client._now", return_value=1000.0) as m:
        yield m


@pytest.mark.unit
class TestFetchSkill:
    """fetch_skill のテスト（スキルの SKILL.md を取る。fallback を持たない）."""

    def test_fetch_skill_returns_name_version_description_and_body_without_frontmatter(
        self, langfuse_skills
    ):
        """スキルのラベルの版を取り、SKILL.md の frontmatter を除いた本文を返す."""
        langfuse_skills[("good-morning", "staging")] = SKILL_BODY
        langfuse_skills[("good-morning", "production")] = "production の本文"

        assert fetch_skill("good-morning", label="staging") == LangfuseSkill(
            name="good-morning",
            version=1,
            description=FAKE_SKILL_DESCRIPTION,
            body=SKILL_BODY,
        )

    @pytest.mark.parametrize(
        ("skill_md", "body"),
        [
            pytest.param(SKILL_BODY, SKILL_BODY, id="frontmatter なし"),
            pytest.param(
                f"---\nname: good-morning\n---\n\n手順\n\n---\n\n{SKILL_BODY}\n",
                f"手順\n\n---\n\n{SKILL_BODY}",
                id="本文の区切り線は残す",
            ),
            pytest.param(
                f"---\r\nname: good-morning\r\n---\r\n{SKILL_BODY}",
                SKILL_BODY,
                id="CRLF",
            ),
            pytest.param(f"---\n---\n{SKILL_BODY}", SKILL_BODY, id="空の frontmatter"),
            pytest.param("---\nname: good-morning\n---", "", id="frontmatter だけ"),
        ],
    )
    def test_fetch_skill_removes_only_leading_frontmatter(
        self, langfuse_skills, skill_md, body
    ):
        """先頭の frontmatter だけを除き、本文は前後の空白を除いて返す."""
        langfuse_skills[("good-morning", "staging")] = skill_md

        assert fetch_skill("good-morning", label="staging").body == body

    @pytest.mark.parametrize(
        "files",
        [
            pytest.param({"references/notes.md": "付属"}, id="SKILL.md がない"),
            pytest.param({"SKILL.md": None}, id="SKILL.md の本文がない"),
        ],
    )
    @patch("langfuse.get_client")
    def test_fetch_skill_without_skill_md_content_raises_skill_error(
        self, mock_get_client, files
    ):
        """SKILL.md の本文が返らなければ LangfuseSkillError."""
        get = mock_get_client.return_value.api.skills.get
        get.return_value = skill_version("good-morning", files)

        with pytest.raises(LangfuseSkillError, match="good-morning.*staging"):
            fetch_skill("good-morning", label="staging")

    def test_fetch_skill_without_version_for_label_raises_skill_error_with_cause(
        self, langfuse_skills, caplog
    ):
        """そのラベルの版がなければ LangfuseSkillError（元の例外を原因に持ち、warning を出す）."""
        from langfuse.api import NotFoundError

        langfuse_skills[("good-morning", "production")] = SKILL_BODY

        with (
            caplog.at_level(logging.WARNING, logger=CLIENT_LOGGER),
            pytest.raises(LangfuseSkillError, match="good-morning") as exc_info,
        ):
            fetch_skill("good-morning", label="staging")

        assert isinstance(exc_info.value.__cause__, NotFoundError)
        assert "good-morning" in caplog.text

    def test_fetch_skill_without_version_for_label_warns_without_traceback(
        self, langfuse_skills, caplog
    ):
        """版が見つからないのは登録の誤りなので、warning は名前とラベルだけでスタックを付けない."""
        with (
            caplog.at_level(logging.WARNING, logger=CLIENT_LOGGER),
            pytest.raises(LangfuseSkillError),
        ):
            fetch_skill("good-morning", label="staging")

        [record] = [r for r in caplog.records if r.name == CLIENT_LOGGER]
        assert record.exc_info is None
        assert "good-morning" in record.getMessage()
        assert "staging" in record.getMessage()

    def test_fetch_skill_when_langfuse_unreachable_raises_skill_error(
        self, langfuse_unreachable
    ):
        """Langfuse に届かなければ LangfuseSkillError（元の例外を原因に持つ）."""
        with pytest.raises(LangfuseSkillError) as exc_info:
            fetch_skill("good-morning", label="staging")

        assert isinstance(exc_info.value.__cause__, httpx.ConnectError)

    def test_fetch_skill_when_langfuse_unreachable_warns_with_traceback(
        self, langfuse_unreachable, caplog
    ):
        """届かないなどの想定外の失敗は、原因を追えるよう warning にスタックを付ける."""
        with (
            caplog.at_level(logging.WARNING, logger=CLIENT_LOGGER),
            pytest.raises(LangfuseSkillError),
        ):
            fetch_skill("good-morning", label="staging")

        [record] = [r for r in caplog.records if r.name == CLIENT_LOGGER]
        assert record.exc_info is not None

    def test_fetch_skill_within_ttl_returns_cached_skill_without_asking_again(
        self, langfuse_skills, clock
    ):
        """取ってから TTL の間は、Langfuse に聞かずに取ったものを返す."""
        langfuse_skills[("good-morning", "staging")] = SKILL_BODY
        first = fetch_skill("good-morning", label="staging")
        langfuse_skills[("good-morning", "staging")] = "新しい本文"
        clock.return_value += SKILL_CACHE_TTL_SECONDS - 1

        assert fetch_skill("good-morning", label="staging") is first

    def test_fetch_skill_after_ttl_fetches_again(self, langfuse_skills, clock):
        """TTL を過ぎたら取り直す."""
        langfuse_skills[("good-morning", "staging")] = SKILL_BODY
        fetch_skill("good-morning", label="staging")
        langfuse_skills[("good-morning", "staging")] = "新しい本文"
        clock.return_value += SKILL_CACHE_TTL_SECONDS

        assert fetch_skill("good-morning", label="staging").body == "新しい本文"

    def test_fetch_skill_caches_each_label_separately(self, langfuse_skills, clock):
        """キャッシュは名前とラベルの組ごとに持つ."""
        langfuse_skills[("good-morning", "staging")] = SKILL_BODY
        langfuse_skills[("good-morning", "production")] = "production の本文"
        fetch_skill("good-morning", label="staging")

        assert (
            fetch_skill("good-morning", label="production").body == "production の本文"
        )

    def test_fetch_skill_after_ttl_when_unreachable_returns_stale_skill_with_warning(
        self, fake_langfuse, langfuse_skills, clock, caplog
    ):
        """TTL を過ぎて取り直しに失敗したら、warning を出して前に取ったものを返す."""
        langfuse_skills[("good-morning", "staging")] = SKILL_BODY
        first = fetch_skill("good-morning", label="staging")
        clock.return_value += SKILL_CACHE_TTL_SECONDS
        fake_langfuse.unreachable = True

        with caplog.at_level(logging.WARNING, logger=CLIENT_LOGGER):
            assert fetch_skill("good-morning", label="staging") is first

        assert "good-morning" in caplog.text

    def test_fetch_skill_after_failed_refresh_returns_stale_without_asking_again_within_ttl(
        self, fake_langfuse, langfuse_skills, clock
    ):
        """取り直しに失敗した後は、次の TTL が過ぎるまで Langfuse に聞かずに前のものを返す."""
        langfuse_skills[("good-morning", "staging")] = SKILL_BODY
        first = fetch_skill("good-morning", label="staging")
        clock.return_value += SKILL_CACHE_TTL_SECONDS
        fake_langfuse.unreachable = True
        fetch_skill("good-morning", label="staging")
        asked = len(fake_langfuse.api.skills.calls)
        clock.return_value += SKILL_CACHE_TTL_SECONDS - 1

        assert fetch_skill("good-morning", label="staging") is first
        assert len(fake_langfuse.api.skills.calls) == asked

    def test_fetch_skill_after_failed_refresh_fetches_again_after_another_ttl(
        self, fake_langfuse, langfuse_skills, clock
    ):
        """取り直しに失敗しても、次の TTL が過ぎたらもう一度取りに行く."""
        langfuse_skills[("good-morning", "staging")] = SKILL_BODY
        fetch_skill("good-morning", label="staging")
        clock.return_value += SKILL_CACHE_TTL_SECONDS
        fake_langfuse.unreachable = True
        fetch_skill("good-morning", label="staging")
        fake_langfuse.unreachable = False
        langfuse_skills[("good-morning", "staging")] = "新しい本文"
        clock.return_value += SKILL_CACHE_TTL_SECONDS

        assert fetch_skill("good-morning", label="staging").body == "新しい本文"

    def test_fetch_skill_when_refresh_fails_keeps_newer_skill_cached_meanwhile(
        self, fake_langfuse, langfuse_skills, clock
    ):
        """取り直しを待つ間に別の呼び出しが入れた新しい版を、取り直しの失敗で前の版に戻さない."""
        langfuse_skills[("good-morning", "staging")] = SKILL_BODY
        fetch_skill("good-morning", label="staging")
        langfuse_skills[("good-morning", "staging")] = "新しい本文"
        clock.return_value += SKILL_CACHE_TTL_SECONDS
        skills_api = fake_langfuse.api.skills
        answer = skills_api.get

        def fail_after_fresh_fetch_from_another_thread(*_args, **_options):
            # 取り直しの応答を待つ間に、別のスレッド（admin の取り込みなど）が新しい版を入れる
            skills_api.get = answer
            fetch_skill("good-morning", label="staging", fresh=True)
            raise httpx.ConnectError("Langfuse に届きません")

        skills_api.get = fail_after_fresh_fetch_from_another_thread
        fetch_skill("good-morning", label="staging")

        assert fetch_skill("good-morning", label="staging").body == "新しい本文"

    def test_fetch_skill_after_ttl_without_skill_md_content_returns_stale_skill(
        self, fake_langfuse, langfuse_skills, clock
    ):
        """取り直した版に SKILL.md の本文がなければ、前に取ったものを返す（届かないときと同じ扱い）."""
        langfuse_skills[("good-morning", "staging")] = SKILL_BODY
        first = fetch_skill("good-morning", label="staging")
        clock.return_value += SKILL_CACHE_TTL_SECONDS
        fake_langfuse.api.skills.get = lambda *_args, **_options: skill_version(
            "good-morning", {"references/notes.md": "付属"}, label="staging"
        )

        assert fetch_skill("good-morning", label="staging") is first

    def test_fetch_skill_after_ttl_when_version_is_gone_raises_and_forgets_it(
        self, fake_langfuse, langfuse_skills, clock
    ):
        """TTL を過ぎて版が見つからなくなったら、前に取ったものは返さず、忘れる."""
        langfuse_skills[("good-morning", "staging")] = SKILL_BODY
        fetch_skill("good-morning", label="staging")
        del langfuse_skills[("good-morning", "staging")]
        clock.return_value += SKILL_CACHE_TTL_SECONDS

        with pytest.raises(LangfuseSkillError):
            fetch_skill("good-morning", label="staging")
        # 忘れているので、その後 Langfuse に届かなくなっても前のものは返らない
        fake_langfuse.unreachable = True
        with pytest.raises(LangfuseSkillError):
            fetch_skill("good-morning", label="staging")

    def test_fetch_skill_with_fresh_ignores_cached_skill_within_ttl(
        self, langfuse_skills, clock
    ):
        """fresh なら、TTL の間でも前に取ったものを使わずに取り直す."""
        langfuse_skills[("good-morning", "staging")] = SKILL_BODY
        fetch_skill("good-morning", label="staging")
        langfuse_skills[("good-morning", "staging")] = "新しい本文"

        fresh = fetch_skill("good-morning", label="staging", fresh=True)

        assert fresh.body == "新しい本文"

    def test_fetch_skill_with_fresh_keeps_fetched_skill_for_later_calls(
        self, fake_langfuse, langfuse_skills, clock
    ):
        """fresh で取ったものは、その後の呼び出しに Langfuse へ聞かずに返る."""
        langfuse_skills[("good-morning", "staging")] = SKILL_BODY
        fetch_skill("good-morning", label="staging")
        langfuse_skills[("good-morning", "staging")] = "新しい本文"
        fresh = fetch_skill("good-morning", label="staging", fresh=True)
        asked = len(fake_langfuse.api.skills.calls)

        assert fetch_skill("good-morning", label="staging") is fresh
        assert len(fake_langfuse.api.skills.calls) == asked

    def test_fetch_skill_with_fresh_when_unreachable_raises_instead_of_returning_stale(
        self, fake_langfuse, langfuse_skills, clock
    ):
        """fresh の取り直しに失敗したら、前に取ったものは返さず LangfuseSkillError."""
        langfuse_skills[("good-morning", "staging")] = SKILL_BODY
        fetch_skill("good-morning", label="staging")
        fake_langfuse.unreachable = True

        with pytest.raises(LangfuseSkillError) as exc_info:
            fetch_skill("good-morning", label="staging", fresh=True)

        assert isinstance(exc_info.value.__cause__, httpx.ConnectError)

    def test_fetch_skill_with_fresh_when_unreachable_keeps_cached_skill_for_later_calls(
        self, fake_langfuse, langfuse_skills, clock
    ):
        """fresh の取り直しに失敗しても、前に取ったものは忘れない（その後の呼び出しには返る）."""
        langfuse_skills[("good-morning", "staging")] = SKILL_BODY
        first = fetch_skill("good-morning", label="staging")
        fake_langfuse.unreachable = True
        with pytest.raises(LangfuseSkillError):
            fetch_skill("good-morning", label="staging", fresh=True)

        assert fetch_skill("good-morning", label="staging") is first

    def test_fetch_skill_with_fresh_when_version_is_gone_raises_and_forgets_it(
        self, fake_langfuse, langfuse_skills, clock
    ):
        """fresh で版が見つからなくなっていたら、前に取ったものを忘れる（期限内でも返さない）."""
        langfuse_skills[("good-morning", "staging")] = SKILL_BODY
        fetch_skill("good-morning", label="staging")
        del langfuse_skills[("good-morning", "staging")]

        with pytest.raises(LangfuseSkillError):
            fetch_skill("good-morning", label="staging", fresh=True)
        # 忘れているので、期限内でも、Langfuse に届かなくなっても前のものは返らない
        fake_langfuse.unreachable = True
        with pytest.raises(LangfuseSkillError):
            fetch_skill("good-morning", label="staging")


# 本物の Langfuse に作った確認用のスキル（tests/fixtures/langfuse_skill_version.json）
RECORDED_SKILL = LangfuseSkill(
    name="zz-probe-skill-fetch",
    version=1,
    description='確認用: 前提を確かめる "probe" #1 — 説明: コロンと引用符',
    body="# 手順\n\n1. 一行目（行末に空白）   \n\n---\n\n2. 区切り線の後ろ",
)


@pytest.mark.unit
class TestFetchSkillOverHttp:
    """fetch_skill が SDK の実物の `api` クライアントを通して送る内容と、応答の解釈."""

    def test_fetch_skill_parses_recorded_langfuse_response(self, langfuse_http):
        """本物の Langfuse から取った応答を、名前・版・説明・frontmatter を除いた本文に読める."""
        langfuse_http.respond = lambda _request: httpx.Response(
            200, json=recorded_skill_version()
        )

        assert fetch_skill(RECORDED_SKILL.name, label="latest") == RECORDED_SKILL

    def test_fetch_skill_requests_labeled_version_with_content(self, langfuse_http):
        """スキル名のパスに、ラベルと「本文も含める」を付けて 1 回だけ送る."""
        langfuse_http.respond = lambda _request: httpx.Response(
            200, json=recorded_skill_version()
        )

        fetch_skill(RECORDED_SKILL.name, label="latest")

        [request] = langfuse_http.requests
        assert request.method == "GET"
        assert request.url.path == f"/api/public/skills/{RECORDED_SKILL.name}"
        assert dict(request.url.params) == {"label": "latest", "includeContent": "true"}

    def test_fetch_skill_when_langfuse_answers_404_raises_skill_error_caused_by_not_found(
        self, langfuse_http
    ):
        """そのラベルの版がない（404）なら LangfuseSkillError（原因は SDK の NotFoundError）."""
        from langfuse.api import NotFoundError

        with pytest.raises(LangfuseSkillError, match="good-morning") as exc_info:
            fetch_skill("good-morning", label="staging")

        assert isinstance(exc_info.value.__cause__, NotFoundError)

    @pytest.mark.parametrize("status", [408, 409, 429, 500, 503])
    def test_fetch_skill_when_langfuse_answers_retryable_error_asks_only_once(
        self, langfuse_http, status
    ):
        """SDK が既定では試し直す応答でも、再試行させず（リクエストの中で待たない）LangfuseSkillError."""
        langfuse_http.respond = lambda _request: httpx.Response(
            status, json={"message": "error"}, headers={"Retry-After": "60"}
        )

        with pytest.raises(LangfuseSkillError):
            fetch_skill("good-morning", label="staging")

        assert len(langfuse_http.requests) == 1

    def test_fetch_skill_when_request_times_out_raises_skill_error_with_cause(
        self, langfuse_http
    ):
        """応答が来ない（タイムアウト）なら、1 回で諦めて LangfuseSkillError（原因は httpx の例外）."""

        def time_out(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectTimeout("timed out", request=request)

        langfuse_http.respond = time_out

        with pytest.raises(LangfuseSkillError) as exc_info:
            fetch_skill("good-morning", label="staging")

        assert isinstance(exc_info.value.__cause__, httpx.ConnectTimeout)
        assert len(langfuse_http.requests) == 1

    @pytest.mark.parametrize("status", [401, 500, 503])
    def test_fetch_skill_after_ttl_when_langfuse_answers_error_returns_stale_skill(
        self, langfuse_http, clock, status
    ):
        """取り直しがエラーの応答（見つからない以外）なら、前に取ったものを返す."""
        langfuse_http.respond = lambda _request: httpx.Response(
            200, json=recorded_skill_version()
        )
        first = fetch_skill(RECORDED_SKILL.name, label="latest")
        clock.return_value += SKILL_CACHE_TTL_SECONDS
        langfuse_http.respond = lambda _request: httpx.Response(
            status, json={"message": "error"}
        )

        assert fetch_skill(RECORDED_SKILL.name, label="latest") is first
