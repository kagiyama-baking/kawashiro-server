"""Agent Skills（AgentSkill）の管理画面（一覧・追加・変更）のテスト."""

import pytest
from django.urls import reverse

from integrations.langfuse.client import fetch_skill
from integrations.llm.models import AgentSkill
from tests.fixtures.factories import AgentSkillFactory
from tests.fixtures.langfuse import skill_md

MORNING_DESCRIPTION = "朝のあいさつ（「おはよう」など）"

# 以前の、本文のプロンプト名の接頭辞（いまはスキル名がそのままプロンプト名なので画面に出さない）
OLD_PROMPT_NAME_PREFIX = "companion-skill-"


def _skill_form_data(**fields) -> dict:
    """Agent Skills の追加フォームの送信内容（説明は入力しない）."""
    return {
        "name": "good-morning",
        "label": "staging",
        "is_enabled": "on",
        **fields,
    }


@pytest.fixture(autouse=True)
def morning_skill(langfuse_skills):
    """Langfuse の代役に、good-morning のスキル（staging）を置く（管理画面のテストは Langfuse へ出ない）."""
    langfuse_skills[("good-morning", "staging")] = skill_md(
        MORNING_DESCRIPTION, "朝のあいさつをする"
    )
    return langfuse_skills


def _content(response) -> str:
    """画面の HTML."""
    return response.content.decode()


def _page_url(page: str, skill: AgentSkill) -> str:
    """Agent Skills の一覧・追加・変更（skill の）画面の URL."""
    if page == "change":
        return reverse("admin:llm_config_agentskill_change", args=[skill.pk])
    return reverse(f"admin:llm_config_agentskill_{page}")


@pytest.mark.integration
@pytest.mark.django_db
class TestAgentSkillAdmin:
    """Agent Skills の一覧・追加・変更の画面."""

    def test_changelist_shows_label_without_prompt_name_column(self, admin_site_client):
        """一覧には名前・ラベル・有効が並び、本文のプロンプト名の列はない（名前がプロンプト名）."""
        AgentSkillFactory(name="good-morning", label="staging")

        response = admin_site_client.get(
            reverse("admin:llm_config_agentskill_changelist")
        )

        assert response.status_code == 200
        content = _content(response)
        assert '<td class="field-label">staging</td>' in content
        assert "field-langfuse_prompt_name" not in content

    @pytest.mark.parametrize("page", ["changelist", "add", "change"])
    def test_page_never_shows_old_prompt_name_prefix(self, admin_site_client, page):
        """一覧・追加・変更のどの画面にも、以前のプロンプト名の接頭辞（companion-skill-）は出ない."""
        skill = AgentSkillFactory(name="good-morning")

        response = admin_site_client.get(_page_url(page, skill))

        assert response.status_code == 200
        assert OLD_PROMPT_NAME_PREFIX not in _content(response)

    def test_change_page_shows_description_as_read_only(self, admin_site_client):
        """変更画面の説明は読み取り専用（入力するのは名前・有効・ラベル。説明は Langfuse から取り込む）."""
        skill = AgentSkillFactory(name="good-morning")

        response = admin_site_client.get(
            reverse("admin:llm_config_agentskill_change", args=[skill.pk])
        )

        adminform = response.context["adminform"]
        assert adminform.readonly_fields == ("description",)
        assert set(adminform.form.fields) == {"name", "label", "is_enabled"}

    def test_add_page_explains_body_is_skill_md_of_langfuse_skill_with_same_name(
        self, admin_site_client
    ):
        """追加画面の説明に、本文はスキル名と同じ名前の Langfuse のスキルの SKILL.md から読むと出す."""
        response = admin_site_client.get(reverse("admin:llm_config_agentskill_add"))

        assert (
            "スキル名と同じ名前の Langfuse のスキル（Skills）の SKILL.md"
            in _content(response)
        )

    def test_add_with_valid_values_creates_skill_with_description_from_langfuse(
        self, admin_site_client
    ):
        """追加画面から名前・ラベル・有効を入れて登録すると、説明は Langfuse のスキルから取り込む.

        送られてきた説明は使わない（説明の正は SKILL.md の frontmatter）。
        """
        response = admin_site_client.post(
            reverse("admin:llm_config_agentskill_add"),
            _skill_form_data(description="フォームから送った説明"),
        )

        assert response.status_code == 302
        skill = AgentSkill.objects.get()
        assert (skill.name, skill.description, skill.label, skill.is_enabled) == (
            "good-morning",
            MORNING_DESCRIPTION,
            "staging",
            True,
        )

    def test_add_without_langfuse_skill_saves_with_empty_description_and_warns(
        self, admin_site_client, morning_skill
    ):
        """Langfuse にそのラベルのスキルがなくても登録はでき、説明は空のまま警告を出す."""
        morning_skill.clear()

        response = admin_site_client.post(
            reverse("admin:llm_config_agentskill_add"), _skill_form_data(), follow=True
        )

        assert AgentSkill.objects.get().description == ""
        assert "Langfuse から説明を取り込めませんでした" in _content(response)

    def test_change_without_langfuse_skill_keeps_description_and_warns(
        self, admin_site_client, morning_skill
    ):
        """Langfuse から取れないときに保存しても（無効にするなど）、前に取り込んだ説明は残る."""
        skill = AgentSkillFactory(
            name="good-morning", label="staging", description="前に取り込んだ説明"
        )
        morning_skill.clear()

        response = admin_site_client.post(
            reverse("admin:llm_config_agentskill_change", args=[skill.pk]),
            _skill_form_data(is_enabled=""),
            follow=True,
        )

        skill.refresh_from_db()
        assert (skill.description, skill.is_enabled) == ("前に取り込んだ説明", False)
        assert "Langfuse から説明を取り込めませんでした" in _content(response)

    def test_change_takes_in_current_description_from_langfuse(self, admin_site_client):
        """保存し直すと、説明を Langfuse のいまの説明に取り込み直す."""
        skill = AgentSkillFactory(
            name="good-morning", label="staging", description="前に取り込んだ説明"
        )

        admin_site_client.post(
            reverse("admin:llm_config_agentskill_change", args=[skill.pk]),
            _skill_form_data(),
        )

        skill.refresh_from_db()
        assert skill.description == MORNING_DESCRIPTION

    def test_change_right_after_langfuse_edit_takes_in_new_description(
        self, admin_site_client, morning_skill
    ):
        """Langfuse で説明を直した直後（キャッシュの期限内）に保存し直しても、新しい説明を取り込む."""
        skill = AgentSkillFactory(name="good-morning", label="staging")
        url = reverse("admin:llm_config_agentskill_change", args=[skill.pk])
        admin_site_client.post(url, _skill_form_data())
        morning_skill[("good-morning", "staging")] = skill_md(
            "直した説明", "朝のあいさつをする"
        )

        admin_site_client.post(url, _skill_form_data())

        skill.refresh_from_db()
        assert skill.description == "直した説明"

    def test_change_when_langfuse_unreachable_with_cached_skill_warns_and_keeps_description(
        self, admin_site_client, fake_langfuse
    ):
        """実行の経路が取ったものがキャッシュにあっても、届かなければ警告を出して説明は前のまま."""
        skill = AgentSkillFactory(
            name="good-morning", label="staging", description="前に取り込んだ説明"
        )
        fetch_skill("good-morning", label="staging")
        fake_langfuse.unreachable = True

        response = admin_site_client.post(
            reverse("admin:llm_config_agentskill_change", args=[skill.pk]),
            _skill_form_data(),
            follow=True,
        )

        skill.refresh_from_db()
        assert skill.description == "前に取り込んだ説明"
        assert "Langfuse から説明を取り込めませんでした" in _content(response)

    def test_change_reports_version_of_langfuse_skill_taken_in(
        self, admin_site_client, fake_langfuse
    ):
        """取り込んだら、どの版の説明かをメッセージに出す（ラベルの付け替え忘れに気づける）."""
        fake_langfuse.skill_versions[("good-morning", "staging")] = 3
        skill = AgentSkillFactory(name="good-morning", label="staging")

        response = admin_site_client.post(
            reverse("admin:llm_config_agentskill_change", args=[skill.pk]),
            _skill_form_data(),
            follow=True,
        )

        assert "説明を Langfuse のスキル（v3）から取り込みました" in _content(response)

    def test_add_with_too_long_langfuse_description_saves_first_1024_chars(
        self, admin_site_client, morning_skill
    ):
        """Langfuse の説明が 1024 字を超えていたら、写しは先頭の 1024 字にする."""
        morning_skill[("good-morning", "staging")] = skill_md("あ" * 1025, "本文")

        admin_site_client.post(
            reverse("admin:llm_config_agentskill_add"), _skill_form_data()
        )

        assert AgentSkill.objects.get().description == "あ" * 1024

    def test_add_with_duplicate_name_shows_error_and_saves_nothing(
        self, admin_site_client
    ):
        """登録済みの名前で追加すると、名前のエラーを表示して保存しない."""
        AgentSkillFactory(name="good-morning")

        response = admin_site_client.post(
            reverse("admin:llm_config_agentskill_add"), _skill_form_data()
        )

        assert response.status_code == 200
        assert "name" in response.context["adminform"].form.errors
        assert AgentSkill.objects.count() == 1
