"""AI設定（LLM設定・サービス設定・Prompts・Agent Skills）の管理画面."""

from django import forms
from django.contrib import admin, messages

from integrations.langfuse.client import fetch_skill
from integrations.langfuse.exceptions import LangfuseSkillError

from .models import AgentSkill, LLMProviderConfig, LLMServiceConfig, Prompt


class LLMProviderConfigForm(forms.ModelForm):
    """LLMProviderConfig用のカスタムフォーム."""

    proxy_api_key = forms.CharField(
        label="Virtual Key",
        widget=forms.PasswordInput(
            attrs={
                "placeholder": "sk-...",
                "autocomplete": "off",
            },
            render_value=False,
        ),
        required=False,
        help_text="LiteLLM Virtual Keyを入力してください。空のままにすると環境変数LITELLM_MASTER_KEYを使用します。",
    )

    class Meta:
        model = LLMProviderConfig
        fields = ["name", "model_alias"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and self.instance._encrypted_proxy_api_key:
            self.fields[
                "proxy_api_key"
            ].help_text = (
                "Virtual Keyは既に設定されています。変更する場合のみ入力してください。"
            )

    def save(self, commit=True):
        instance = super().save(commit=False)
        proxy_api_key = self.cleaned_data.get("proxy_api_key")
        if proxy_api_key:
            instance.proxy_api_key = proxy_api_key
        if commit:
            instance.save()
        return instance


@admin.register(LLMProviderConfig)
class LLMProviderConfigAdmin(admin.ModelAdmin):
    """LLM設定管理画面."""

    form = LLMProviderConfigForm

    list_display = [
        "name",
        "model_alias",
        "has_virtual_key",
        "updated_at",
    ]
    search_fields = ["name", "model_alias"]
    readonly_fields = ["created_at", "updated_at"]

    fieldsets = (
        (
            "基本設定",
            {
                "fields": ("name", "model_alias"),
                "description": "設定名とLiteLLM Proxyのモデルエイリアスを設定します。",
            },
        ),
        (
            "認証設定",
            {
                "fields": ("proxy_api_key",),
                "description": (
                    "LiteLLM Virtual Keyを設定します。"
                    "マスターキーではなくサービス専用のVirtual Keyを使うことで、"
                    "コスト上限の設定やアクセスログの識別が可能になります。"
                ),
            },
        ),
        (
            "メタ情報",
            {
                "fields": ("created_at", "updated_at"),
                "classes": ("collapse",),
            },
        ),
    )

    @admin.display(boolean=True, description="Virtual Key")
    def has_virtual_key(self, obj):
        """Virtual Keyが設定されているかを表示."""
        return bool(obj._encrypted_proxy_api_key)


@admin.register(LLMServiceConfig)
class LLMServiceConfigAdmin(admin.ModelAdmin):
    """サービス設定管理画面（サービスごとに使う LLM設定を割り当てる）."""

    list_display = [
        "service_name",
        "provider_config",
        "is_active",
        "timeout",
    ]
    list_filter = ["is_active"]
    readonly_fields = ["created_at", "updated_at"]

    fieldsets = (
        (
            "基本設定",
            {
                "fields": ("service_name", "provider_config", "is_active"),
                "description": "サービスごとに使用するLLM設定を選択します。",
            },
        ),
        (
            "詳細設定",
            {
                "fields": ("timeout",),
            },
        ),
        (
            "メタ情報",
            {
                "fields": ("created_at", "updated_at"),
                "classes": ("collapse",),
            },
        ),
    )


@admin.register(Prompt)
class PromptAdmin(admin.ModelAdmin):
    """Prompts 管理（各機能の設定は、ここで登録したプロンプトから選ぶ）."""

    list_display = ("name", "label", "description")
    list_filter = ("label",)
    # 各機能の設定のプロンプトの欄（autocomplete）も、この検索で候補を出す
    search_fields = ("name", "description")
    readonly_fields = ("created_at", "updated_at")

    fieldsets = (
        (
            "プロンプト",
            {
                "fields": ("name", "description"),
                "description": (
                    "本文は、プロンプト名と同じ名前の Langfuse の text プロンプトを、下のラベルで"
                    "読みます。フォールバックはありません（Langfuse から取れなければ、この"
                    "プロンプトを使う機能は止まります）。各機能の設定（HN Agent / Companion / "
                    "Talk）は、ここで登録したプロンプトから選びます。"
                ),
            },
        ),
        (
            "Langfuse",
            {
                "fields": ("label",),
            },
        ),
        (
            "メタ情報",
            {
                "fields": ("created_at", "updated_at"),
                "classes": ("collapse",),
            },
        ),
    )


@admin.register(AgentSkill)
class AgentSkillAdmin(admin.ModelAdmin):
    """Agent Skills 管理（各エージェントの設定は、ここで登録したスキルから使うものを選ぶ）.

    説明は入力させず、保存のたびに Langfuse のスキルから取り込む（正は SKILL.md）。
    """

    readonly_fields = ("description",)
    list_display = ("name", "label", "is_enabled")
    list_filter = ("is_enabled", "label")
    search_fields = ("name", "description")

    fieldsets = (
        (
            "スキル",
            {
                "fields": ("name", "description", "is_enabled"),
                "description": (
                    "本文は、スキル名と同じ名前の Langfuse のスキル（Skills）の SKILL.md を、"
                    "下のラベルで読みます。フォールバックはありません。説明は保存したときに"
                    " SKILL.md の description から取り込みます（ここでは入力しません）。"
                ),
            },
        ),
        (
            "Langfuse",
            {
                "fields": ("label",),
            },
        ),
    )

    def save_model(self, request, obj, form, change):
        """保存の前に、説明を Langfuse のスキルから取り込む.

        Langfuse で直した直後の保存でもいまの説明になるよう、キャッシュを使わずに取り直す
        （`fresh=True`）。取れたら、どの版から取り込んだかを伝える。取れないときも保存は
        止めない（取れないスキルを無効にできるように）。説明は前のまま（新規なら空）にして、
        警告を出す。説明の写しは項目の長さ（1024 字）までにする。メッセージは保存の後に出す
        （保存できなかったのに「取り込みました」と残さない）。
        """
        try:
            langfuse_skill = fetch_skill(obj.name, label=obj.label, fresh=True)
        except LangfuseSkillError as exc:
            level = messages.WARNING
            message = (
                f"Langfuse から説明を取り込めませんでした（{exc}）。"
                "説明は前のままです。Langfuse にこの名前・ラベルのスキルがあるか確かめて、"
                "保存し直してください。"
            )
        else:
            max_length = AgentSkill._meta.get_field("description").max_length
            obj.description = langfuse_skill.description[:max_length]
            level = messages.INFO
            message = f"説明を Langfuse のスキル（v{langfuse_skill.version}）から取り込みました。"
        super().save_model(request, obj, form, change)
        self.message_user(request, message, level=level)
