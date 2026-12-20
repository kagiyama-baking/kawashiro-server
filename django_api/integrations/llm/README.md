# LLM / Langfuse 統合（integrations/llm + integrations/langfuse）

LLM 接続・プロンプト管理・観測と、全エージェントで共有するプロンプト（Prompts）・スキル（Agent Skills）に関する **唯一の正（SSOT）** です。`integrations/llm`（Django アプリラベル `llm_config`）と `integrations/langfuse`（同 `langfuse_integration`）の 2 アプリをまとめて扱います。

## 1. 概要と 3 レイヤ責務分離

「どのモデルに繋ぐか」「どのテキストを渡すか」「いつ呼ぶか」を独立して差し替えられるよう、3 つのレイヤに分離しています。

| レイヤ | 責務 | 管理場所 | 実体 |
|---|---|---|---|
| **LLM 接続** | どのモデルに、どの鍵で繋ぐか | Django admin「AI設定」の「LLM設定」「サービス設定」 | `LLMProviderConfig` / `LLMServiceConfig` |
| **プロンプト管理** | どのテキストを渡すか | Django admin「AI設定」の「Prompts」「Agent Skills」+ Langfuse UI | `Prompt` / `AgentSkill`（どちらも全エージェントで共有）+ Langfuse 側の実体（text プロンプトとスキル） |
| **機能設定** | いつ・どのプロンプトで呼ぶか | Django admin「HackerNews Agent設定」「Companion 設定」「Talk 設定」 | `HNAgentConfig` / `CompanionConfig` / `TalkSetting` |

各機能の設定は、Prompts に登録したプロンプトを外部キーで選びます（HN Agent 設定の 8 本、Companion 設定・Talk 設定のシステムプロンプト）。スキル（Agent Skills）は、登録したスキルから使うものを選びます（Companion 設定のスキルと、Talk 設定のシーン）。**どちらも、名前が本文を取る Langfuse 上の名前そのもの**です（プロンプト名は text プロンプトの名前、スキル名はスキル（Skills）の名前）。本文はその名前とラベルで Langfuse から取ります。**フォールバックはありません**（取れなければ、そのプロンプトを使う機能は止まる。スキルが取れないときの扱いは、使い方で分かれる。§7）。

モデルを差し替えるときは admin の「AI設定 → LLM設定」だけ、プロンプトを変えるときは Langfuse UI だけを触ればよく、コード変更もデプロイも不要です（スキルの説明を直したときだけは、admin でそのスキルを保存し直して、説明の写しを取り込みます。§4 の「Agent Skills」）。

## 2. 構成要素

- **LiteLLM Proxy**（外部サービス / internal.kagiyama.net 管理）
  OpenAI 互換エンドポイント。`model_alias`（例: `bedrock/moonshotai.kimi-k2.5`）を受けて実プロバイダーへルーティングし、モデル差し替え・コスト集計・Virtual Key 発行を一元化します。接続先は環境変数 `LITELLM_PROXY_URL`（既定 `http://litellm-proxy:4000/v1`）。
- **Langfuse**（外部サービス / SaaS or self-hosted）
  LLM 呼び出しの観測（traces / generations / spans）と、バージョン管理付きのプロンプトテンプレートとスキル（Skills）を提供。環境変数 `LANGFUSE_SECRET_KEY` / `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_BASE_URL` / `LANGFUSE_TRACING_ENVIRONMENT` で設定します。**プロンプトとスキルの本文はすべて Langfuse から取る（フォールバックはない）ので、必須です。**
- **`LLMProviderConfig`**（`integrations/llm/models.py`）
  モデルエイリアス + LiteLLM Virtual Key の組。複数の `LLMServiceConfig` から共有参照できます。
- **`LLMServiceConfig`**（同上）
  サービス（`orchestrator` / `detective` / `devils_advocate` / `security_responder` / `talk` / `companion`）ごとに、使用する `LLMProviderConfig`・有効フラグ・タイムアウトを割り当てます。
- **`AgentSkill`**（同上）
  全エージェントで共有するスキル（Agent Skills）。名前・Langfuse のラベル・有効と、説明の写しを持ち、各機能の設定が M2M で選びます（`CompanionConfig.skills` と、シーンとして選ぶ `TalkSetting.skills`）。説明と本文の正は、スキル名と同じ名前の Langfuse のスキル（Skills）の `SKILL.md` で、`fetch_skill` で取ります（§4）。取るのは `resolve_skill(skill)`（`integrations/llm/skills.py`。全エージェント共通。取った版を `LangfuseSkill`（下の `fetch_skill`）のまま返す）で、取れないか本文が空なら `PromptUnavailableError`（`integrations/langfuse/exceptions.py`）です。
- **`Prompt`**（同上。admin の「AI設定 → Prompts」）
  全エージェントで共有するプロンプト。名前は本文を取る Langfuse の text プロンプトの名前そのもので、ラベルでその版を選びます（フォールバックはありません）。`HNAgentConfig`（8 本）/ `TalkSetting` / `CompanionConfig`（システムプロンプト `system_prompt`）から FK で参照されます（§4 の「Prompts」）。本文を取るのは `resolve_prompt_text`（下）です。
- **`get_llm_settings(service_name)`**（`integrations/llm/config.py`）
  `is_active=True` の `LLMServiceConfig` を引いて `LLMSettings` を返します。該当なしなら `LLMConfigurationError`。
- **実行基盤**（`integrations/llm/runtime.py`）
  `get_llm_settings` の結果で PydanticAI のエージェントを LiteLLM Proxy 経由で実行します（§6）。
- **`resolve_prompt_text(prompt, /, **variables)`**（`integrations/llm/prompts.py`。全エージェント共通）
  プロンプト（`Prompt`）の本文を、プロンプト名とラベルで `fetch_text_prompt` で取り、前後の空白を除いて返します。変数を渡すと本文の `{{変数}}` に差し込み（HN Agent の user プロンプト）、渡さなければ展開しません。取れないか空（空白だけ）なら `PromptUnavailableError`（`integrations/langfuse/exceptions.py`。`prompt_name` にプロンプト名、`reason` に理由、取れなかったときは元の `LangfusePromptError` を `__cause__` に持つ）。Langfuse と通信する同期関数なので、イベントループの外で呼びます。HN Agent の 8 本と、Companion・Talk 設定のシステムプロンプトが使います。
- **`fetch_text_prompt(name, *, label, variables=None)`**（`integrations/langfuse/client.py`）
  Langfuse の Text 型プロンプトを名前とラベルで取り、本文を返します（プロジェクトで Langfuse のプロンプトを取る唯一の経路）。`variables`（変数名 → 値の dict）を渡すと、本文の `{{変数}}` を SDK の compile で展開します（値は文字列にし、渡していない変数の `{{x}}` は残ります）。渡さなければ（`None`）compile せず、本文をそのまま返します。取れなければ（`langfuse` を import できない・届かない・未登録・Text 型でない）`LangfusePromptError` で、フォールバックはありません。Prompts の本文（`resolve_prompt_text`）が使います。SDK のプロンプトのキャッシュはそのまま使います（DB のフォールバックではありません）。キャッシュはプロセス（gunicorn のワーカー）ごとで、プロンプト名とラベルで引きます。期限（既定 60 秒）が切れた後の最初の取得は古い本文を返し、裏で取り直します。そのため Langfuse で本文を直しても、反映されるのは取り直した後の実行からです。一度取れた本文は、その後 Langfuse に届かなくなっても返り続けます（取り直しに失敗しても古い本文のまま）。エラーになるのは、そのプロセスのキャッシュにまだないとき（起動の直後や、初めて使うプロンプト）と、Langfuse でプロンプトが見つからなくなってキャッシュから外れた後です。キャッシュにないときは SDK がその場で取りに行き、失敗すると 3 回まで試します（1 回の待ちは SDK の既定で 5 秒）。
- **`fetch_skill(name, *, label, fresh=False)`**（同上）
  Langfuse のスキル（Skills）を名前とラベルで取り、`LangfuseSkill`（スキル名・版の番号・説明・`SKILL.md` の本文）を返します（プロジェクトで Langfuse のスキルを取る唯一の経路）。本文は `SKILL.md` の先頭の frontmatter と前後の空白を除いたもので、付属ファイル（`SKILL.md` 以外）は読みません。取れなければ（`langfuse` を import できない・届かない・そのラベルの版がない・`SKILL.md` の本文が返らない）`LangfuseSkillError` で、フォールバックはありません。実行の経路（`resolve_skill`）と、admin の説明の取り込み（`fresh=True`）が使います。SDK はスキルをキャッシュしないので、取ったスキルはこの関数がプロセス（gunicorn のワーカー）ごとに、スキル名とラベルで 60 秒（`SKILL_CACHE_TTL_SECONDS`）持ちます。期限が切れたらその場で取り直すので、Langfuse で本文を直すと、期限の後の最初の実行から効きます。取り直しに失敗したら warning を出して前に取ったものを返し、次に取り直すのは 60 秒後です（Langfuse に届かない間も、待つのはスキルごとに 60 秒に 1 回まで）。SDK には再試行させないので、1 回の取得は SDK のタイムアウト（既定 5 秒。接続・応答待ちなどの段階ごと）で打ち切られます。そのラベルの版が見つからなくなったときだけは、前のものを返さずに忘れます。エラーになるのは、そのプロセスのキャッシュにまだないとき（起動の直後や、初めて使うスキル）と、忘れた後です。`fresh=True` は Langfuse のいまの内容が要るとき用で、期限内でも取り直し、失敗したら前に取ったものを返さずに `LangfuseSkillError` にします（取れたものはキャッシュに入り、失敗しても前に取ったものは忘れません。版が見つからなくなったときは、こちらでも忘れます）。
- **`langfuse_session(session_id)`**（同上）
  中で実行する処理のトレースと配下の観測に、Langfuse のセッション ID（`session.id`）を伝播する with 文です（`propagate_attributes` を包む）。入った時点の現在のスパン（`@observe` の関数の中ならそのスパン）にも付きます。`None`・空文字なら何もせず、伝播の開始・解除に失敗しても警告ログだけで本処理は続けます。いまは Talk のチャットと Companion が使います（§6 の「Langfuse の Sessions」）。
- **`langfuse_skill_usage(available)`**（同上）
  中で実行する処理の観測に、モデルが使えるスキルの一覧（スキル名と版の番号）を伝える with 文です（`propagate_attributes(skills_available=...)` を包む）。`available` には Langfuse から取った版（`LangfuseSkill`）を渡します。一覧は、入った時点の現在のスパンと、中で始まるスパン（PydanticAI の generation を含む）に付きます。空なら伝播を始めず（空の一覧は送りません）、伝播の開始・解除に失敗しても警告ログだけで本処理は続けます。with 文は、読み込みを記録するオブジェクト（`SkillUsage`。次の項目）を返します。いまは Companion と Talk のチャットが使います（§6 の「Langfuse の Skills の利用状況」）。
- **`SkillUsage.record_load(skill)`**（同上）
  スキルの本文をモデルに渡したことを、Langfuse に読み込みとして記録します。現在のスパンの配下に、`loadSkill` という名前のツールの観測を 1 つ作って閉じます（入力はスキル名、出力はスキル名と版の番号。本文は入れません）。Langfuse はこの観測に付いた一覧から版を引くので、一覧を伝えている間（`langfuse_skill_usage` の with 文の中）にしか記録できないよう、with 文が返すオブジェクトのメソッドにしています。記録に失敗しても警告ログだけで、例外にしません。

## 3. admin 設定と外部サービスの対応

```mermaid
flowchart LR
    subgraph Admin["Django admin"]
        subgraph LLMApp["AI設定（llm_config）"]
            Provider["LLM設定<br/>model_alias + Virtual Key"]
            Service["サービス設定<br/>orchestrator / detective /<br/>devils_advocate / security_responder /<br/>talk / companion"]
            Prompts["Prompts（Prompt）<br/>name + label"]
            Skills["Agent Skills（AgentSkill）<br/>name + label"]
        end
        HN["HackerNews Agent設定"]
        Talk["Talk 設定（TalkSetting）"]
        Companion["Companion 設定（CompanionConfig）"]
    end

    subgraph External["外部サービス"]
        LiteLLM[("LiteLLM Proxy<br/>/v1/chat/completions")]
        Langfuse[("Langfuse<br/>get_prompt(name, label)<br/>api.skills.get(name, label)")]
    end

    Service -->|provider_config| Provider
    HN -->|8本のプロンプト| Prompts
    HN -.->|orchestrator / detective /<br/>devils_advocate / security_responder| Service
    Talk -->|システムプロンプト 1 本| Prompts
    Talk -->|シーンに選ぶスキル| Skills
    Talk -.->|talk| Service
    Companion -->|システムプロンプト 1 本| Prompts
    Companion -->|使うスキルを選ぶ| Skills
    Companion -.->|companion| Service

    Provider ==>|Virtual Key + model_alias| LiteLLM
    Prompts ==>|name@label| Langfuse
    Skills ==>|name@label| Langfuse
```

- **枠「AI設定（llm_config）」**: admin で同じグループ（アプリ）に並ぶモデル。Prompts と Agent Skills は全エージェントで共有するので、機能のアプリではなくここに置く
- **実線**（admin 内）: FK 参照（設定 → Agent Skills は M2M）
- **破線**（admin 内）: `service_name` 経由の紐付け（FK ではなく文字列一致）
- **太線**（admin → 外部）: ランタイムで実際に叩く API

## 4. admin モデルリファレンス

### LLM設定（`LLMProviderConfig`）

| 項目 | 説明 |
|---|---|
| 設定名（`name`） | 識別名。**unique**（例: `Kimi K2.5 本番`, `GPT-4o テスト`） |
| モデルエイリアス（`model_alias`） | LiteLLM Proxy の `model_name`（例: `bedrock/moonshotai.kimi-k2.5`） |
| Virtual Key（`proxy_api_key`） | LiteLLM Virtual Key。**暗号化して保存**（DB カラム `encrypted_proxy_api_key`）。admin ではパスワード入力欄で、既存値は再表示されません |

> **Note:** Virtual Key を空にすると環境変数 `LITELLM_MASTER_KEY` にフォールバックします。マスターキーではなくサービス専用の Virtual Key を使うと、コスト上限の設定とアクセスログの識別が可能になります。

### サービス設定（`LLMServiceConfig`）

| 項目 | 説明 |
|---|---|
| サービス名（`service_name`） | `HN Agent Orchestrator` / `HN Agent Detective` / `HN Agent Devil's Advocate` / `HN Agent Security Responder` / `Talk` / `Companion` の 6 択（`Talk` の旧表示名は `Talk Generator`）。**unique**（1 サービス 1 レコード） |
| LLM設定（`provider_config`） | 使用する `LLMProviderConfig`。`on_delete=PROTECT` のため、参照中の設定は削除できません |
| 有効（`is_active`） | 既定 `True`。**`False` のレコードは `get_llm_settings` から見えず、設定なし扱いでエラーになります** |
| タイムアウト（`timeout`） | API リクエストのタイムアウト秒数（既定 `60`） |

> **Note:** `devils_advocate` / `security_responder` のレコードは migration `llm/0012` で `detective` を雛形として複製生成されます（`provider_config` と `timeout` を引き継ぎ、**`is_active=False`**）。detective が未設定の環境では何も生成されないため、admin から手動作成してください。いずれの場合も、使う前に有効化とプロバイダーの見直しが必要です。

> **Note:** `companion` のレコードは migration `llm/0013` で `talk` を雛形として複製生成されます（`provider_config` と `timeout` を引き継ぎ、**`is_active=False`**。`companion` が既にあれば変更しません）。talk が未設定の環境では何も生成されないため、admin から手動作成してください。いずれの場合も、使う前に有効化とプロバイダーの見直しが必要です。`0012` へ戻すと `companion` のレコードは削除されます。

> **Note（表示名）:** admin のグループ名は `apps.py` の `verbose_name`（「AI設定」。以前は「LLM設定」）で、migration はありません。サービス設定の表示名は migration `llm/0016` で「LLMサービス設定」から「サービス設定」に変えました（`AlterModelOptions`。表示名だけで DB は変えません）。「LLM設定」（`LLMProviderConfig`）とサービス設定の項目名「LLM設定」はそのままです。

### Prompts（`Prompt`）

全エージェントで共有するプロンプト（Langfuse の text プロンプト）です。admin の「AI ツール設定 → AI設定 → Prompts」で登録し、各機能の設定が外部キーで選びます（HN Agent 設定の 8 本と、Companion 設定・Talk 設定のシステムプロンプト `system_prompt`）。並び順は名前順です。

| 項目 | 説明 |
|---|---|
| プロンプト名（`name`） | 本文を取る Langfuse の text プロンプトの名前そのもの（例: `hn-agent-orchestrator`。Langfuse のフォルダは `companion/system` のように `/` で区切る）。**unique**、200 字以内。前後の空白と改行は使えません（`^\S(?:[^\r\n]*\S)?\Z`。途中の改行（CR・LF）も不可、途中の空白は可。admin の入力欄は前後の空白を取り除く） |
| ラベル（`label`） | 本文を取る Langfuse のプロンプトのラベル（既定 `production`。使い分けは [Companion の README の「Langfuse プロンプトのラベル」](../../features/companion/README.md#langfuse-プロンプトのラベル)） |
| 説明（`description`） | 用途の説明（admin の一覧に出る。1 行の入力欄、255 字以内） |

- **プロンプト名がそのまま本文のプロンプト名です。** 本文は `resolve_prompt_text`（§2）が、プロンプト名と同じ名前の Langfuse の text プロンプトを、プロンプトのラベルで取ります（接頭辞などは付けません）。名前を変えると本文を取るプロンプトも変わるので、Langfuse 側のプロンプト名も合わせてください。
- **フォールバックはありません。** Langfuse から取れない（届かない・そのラベルのプロンプトがない・Text 型でない）か、本文が空なら、そのプロンプトを使う機能は止まります（§7）。SDK のキャッシュに一度取れた本文があれば、取り直しに失敗しても古い本文で動き続けます（§2 の `fetch_text_prompt`）。
- 名前が一意なので、1 つの Langfuse のプロンプトを 2 つのラベルで同時に使うことはできません（どちらかのラベルを選ぶ）。
- 表示（`__str__`）は `hn-agent-orchestrator@production`（プロンプト名@ラベル。本文を取るプロンプトとその版）です。設定のプロンプトの欄にそのまま出ます。
- 設定のプロンプトの欄は、検索して選びます（autocomplete。名前と説明が検索対象）。admin の一覧には名前・ラベル・説明が並び、ラベルで絞り込めます。設定から選ばれているプロンプトは消せません（`on_delete=PROTECT`）。
- `save()` は `full_clean()` を呼びます。登録済みの名前や、前後に空白のある名前は、コードから作っても保存されません。

> **Note（表名と内容の型）:** `Prompt` は langfuse_integration アプリの `LangfusePromptRef`（admin の「Langfuse → Langfuseプロンプト参照」）を移したモデルです。migration `llm/0018` が状態だけで作り、`hn_agent/0018`・`companion/0008`・`talk/0020` が設定の外部キーの向き先を替え、`langfuse_integration/0004` が古いモデルを状態から消します（表は変えません）。表は langfuse_integration の `0001` が作った `langfuse_integration_langfusepromptref`（`Meta.db_table`）のままです。既定の表名（`llm_config_prompt`）にそろえるなら、Agent Skills と合わせて後で `AlterModelTable` を足します。Companion 設定と Talk 設定の項目は `system_prompt_ref` から `system_prompt` に改めました（列は `system_prompt_ref_id` から `system_prompt_id` に変わり、値はそのまま）。権限と管理画面の履歴が指す内容の型（ContentType）の行は、`llm/0018` が `langfuse_integration`/`langfusepromptref` から `llm_config`/`prompt` へ付け替えます（id はそのまま。既定の権限の codename と表示名も `<操作>_prompt`・`Can <操作> Prompt` に改めます）。移す先の行もあれば、Agent Skills と同じ規則で 1 つにまとめます（下の「Agent Skills」の Note）。langfuse_integration アプリはモデルを持たなくなりますが（admin のグループも出ません）、これまでの migration（hn_agent・companion・talk の migration が依存する）のために残します。

> **Note（名前の付け替え）:** migration `llm/0019` で、名前を Langfuse のプロンプト名そのものにしました。それまでは Django 側の識別名（`name`）と Langfuse のプロンプト名（`langfuse_prompt_name`）を別に持ち、取れなければフォールバックテキスト（`fallback_text`）を使っていました。前進では、名前を 200 字までにし、名前が Langfuse のプロンプト名と違う行の名前を Langfuse のプロンプト名に付け替え（本文を取る先は変わりません。HN Agent の seed では system の 4 本が `hn-agent-orchestrator-system` → `hn-agent-orchestrator` などになります）、`langfuse_prompt_name` と `fallback_text` の列を消します。付け替えは 2 段（いったん一時の名前 `__llm_config_0019__/<pk>` にする）なので、名前が入れ替わる行があっても一意の制約に触れません。**名前にできない参照があれば、`llm/0018` の最初で、何も変えずに `RuntimeError` で止まります**（`0019` も同じ検査をします）。止まるのは、Langfuse のプロンプト名が空・前後の空白や改行・途中の改行・200 字超の参照と、Langfuse のプロンプト名がほかの参照と重なる（同じプロンプトを 2 つのラベルで使っているなど）参照、名前か Langfuse のプロンプト名が一時の名前で始まる参照です。エラーに直すべき参照（識別名・Langfuse のプロンプト名@ラベル）が並ぶので、この版より前のコード（管理画面の「Langfuse → Langfuseプロンプト参照」か shell）で直してから migrate し直してください（起動時の migrate が止まるので、本番では先にイメージを戻す）。

> **Note（戻し方）:** 移す前の版へ戻すときは、先にこの版のコードで `python manage.py migrate llm_config 0017` を実行します（上の 6 本（`llm/0018`・`0019`、`hn_agent/0018`・`companion/0008`・`talk/0020`・`langfuse_integration/0004`）が外れ、列名と内容の型も元に戻ります。`llm/0019` に依存する `llm/0020`（Agent Skills の項目の説明文と、説明を空で保存できるようにする変更。列は変えません）も一緒に外れます）。`llm/0018` は hn_agent・companion・talk の移す前の最後の migration（`hn_agent/0017`・`companion/0007`・`talk/0019`）に依存するので、どのアプリをそれより前へ戻しても（例: `migrate talk 0018`）、6 本と `llm/0020` が一緒に外れます（一部だけが外れた DB にはならない）。戻すと、`langfuse_prompt_name` は名前と同じ値で、`fallback_text` は空で戻り、HN Agent の seed の system の 4 本は元の識別名に戻ります（その識別名がほかのプロンプトに使われていなければ）。**消したフォールバックテキストと、seed 以外の元の識別名は戻りません**（必要なら、移す前の控え（`dumpdata langfuse_integration.langfusepromptref`）から直す）。0018 までの名前は 100 字までなので、100 字を超える名前のプロンプトがあれば、何も変えずに `RuntimeError` で止まります（名前と Langfuse のプロンプト名を 100 字以内にしてから戻し直す）。イメージだけを古い版に戻すと、古い版のコードが `system_prompt_ref_id` と `langfuse_prompt_name` の列を読むので、HN Agent の調査・Companion・Talk のチャット（API と admin）が 500 になります。

### Agent Skills（`AgentSkill`）

全エージェントで共有するスキル（用途ごとの手順）です。admin の「AI ツール設定 → AI設定 → Agent Skills」で登録し、各機能の設定はその中から使うものを選びます（Companion 設定の「スキル」と、Talk 設定の「シーン」。1 つのスキルを複数の設定で選べます）。スキルは設定への外部キーを持ちません。並び順は名前順です。

| 項目 | 説明 |
|---|---|
| スキル名（`name`） | capability の id で、本文を読む Langfuse のスキル（Skills）の名前そのもの（例: `good-morning`）。**unique**。英小文字・数字をハイフンでつないだ形（`^[a-z0-9]+(-[a-z0-9]+)*\Z`）で 64 字以内。大文字・`_`・`:`・空白、先頭・末尾・連続のハイフンは不可。`instrumentation` は予約（下記） |
| 説明（`description`） | Langfuse のスキルの説明（`SKILL.md` の frontmatter の `description`）の**写し**。admin では入力できず（読み取り専用）、保存のたびに Langfuse から取り込む（1024 字まで。キャッシュを使わずに取り直すので、Langfuse で直した直後の保存でもいまの説明になる。取り込むと、どの版から取り込んだかをメッセージに出す。取れなければ前のまま（新規は空）で警告を出し、保存は止めない）。Talk のシーンの選択肢（フロント）と admin の表示に使う。Companion がモデルに見せる説明はこの写しではなく、実行のたびに Langfuse から取ったもの。直すときは Langfuse で直して、admin で保存し直す |
| ラベル（`label`） | 本文を取る Langfuse のスキルのラベル（既定 `production`。使い分けは [Companion の README の「Langfuse プロンプトのラベル」](../../features/companion/README.md#langfuse-プロンプトのラベル)） |
| 有効（`is_enabled`） | 既定 `True`。無効にしたスキルは、設定で選んでいても使わない |

- **スキル名がそのまま Langfuse のスキル名です。** 本文は、スキル名と同じ名前の Langfuse のスキル（Skills）の `SKILL.md` をスキルのラベルで読みます（接頭辞などは付けません）。名前を変えると本文を読むスキルも変わるので、Langfuse 側のスキル名も合わせてください。名前は capability の id と実行 API の `skill` の値も兼ねるので、変えると API で指定する値も変わります。本文の取り方（フォールバックなし・キャッシュ）は §2 の `fetch_skill` と [Companion の README の「スキル」](../../features/companion/README.md#スキル) を参照してください。
- 表示（`__str__`）は `good-morning@staging`（スキル名@ラベル。本文を読むスキルとその版）です。設定のスキルの選択欄にそのまま出ます。
- 名前の規則は Agent Skills の命名規則（英小文字・数字・ハイフン、64 字以内）に合わせています。`:` を含められないので、PydanticAI の capability の id（`:` は使えない。予約の `deferred_capabilities` も `_` を含むので通らない）にそのまま使えます。Langfuse のスキルは、この規則に合う名前で作ってください。
- **`instrumentation` は予約しています。** `apps.py` の `Agent.instrument_all` により、どの実行にも PydanticAI の Instrumentation（id: `instrumentation`）が入るため、同じ id のスキルを渡すと id の衝突で実行そのものが失敗します（`tests/integrations/llm/test_agent_skill.py` で確認）。
- 説明を `TextField` ではなく `CharField` にしているのは、`full_clean()` で字数の上限を確かめるためです（`TextField` の `max_length` はフォームの入力欄にしか効きません）。
- `save()` は `full_clean()` を呼びます。登録済みの名前で追加すると、admin では名前の欄のエラーになり保存されません。
- **Talk のチャットで使ったスキルは消せません**（チャットセッションがシーンとして `on_delete=PROTECT` で参照する）。使わなくなったら無効にしてください。設定で選んでいるだけのスキルは消せ、選択から外れます。
- admin の一覧には名前・ラベル・有効が並び、有効とラベルで絞り込め、名前と説明で検索できます（名前がそのまま Langfuse のスキル名なので、Langfuse 側の名前の列はありません）。

> **Note（表名と内容の型）:** `AgentSkill` は Companion のアプリから移したモデルです（migration `llm/0014` と `companion/0006`。どちらも表は変えません）。表は companion の `0003` が作った `companion_agentskill`（`Meta.db_table`）、設定の選択の中間表は `companion_companionconfig_skills` のままです。既定の表名（`llm_config_agentskill`）にそろえるなら、後で `AlterModelTable` を足します。権限と管理画面の履歴が指す内容の型（ContentType）の行は、`llm/0014` が companion から llm_config へ付け替えます（id はそのままなので、付けた権限と履歴は移したモデルでも見えます。companion の行がなければ何もしません）。llm_config の行もあれば（戻した状態で新しいコードが作った行など）、その行を指す履歴と権限の付与（グループ・ユーザー）を元の行へ寄せてから消し、1 つにまとめます。戻すときも同じ規則で companion に戻します。移す前の版へ戻す手順は [Companion の README の「構成」](../../features/companion/README.md#構成) を参照してください。

> **Note（名前の付け替え）:** migration `llm/0015` で、スキル名を本文を読む先の名前そのものにしました（当時の読む先は Langfuse の text プロンプト。いまは Langfuse のスキル。下の Note）。それまで本文は text プロンプト `companion-skill-<スキル名>` から読んでいたので、前進では、読む先を変えないよう、既存の全部の行の名前に接頭辞 `companion-skill-` を付けます（例: `good-morning` → `companion-skill-good-morning`。Langfuse 側は変えません）。付け替えると、capability の id と実行 API の `skill` の値も接頭辞付きの名前になります。接頭辞を付けると 64 字を超える名前（49 字以上）が 1 件でもあれば、何も変えずに `RuntimeError` で止まります（起動時の migrate が止まるので、その名前を 48 字以内にし、Langfuse のプロンプト名も `companion-skill-<新しい名前>` に合わせてから起動し直します）。戻すと、接頭辞の付いた名前からだけ外し、接頭辞のない名前（`0015` の後に登録したスキル）は変えません（戻した後は `companion-skill-<名前>` を読みます）。外した名前のスキルがすでにあるか、外した名前が予約した名前（`instrumentation`）になるなら、何も変えずに `RuntimeError` で止まります。

> **Note（text プロンプトからの切り替え）:** この版（migration `llm/0020`）より前は、スキルの本文をスキル名と同じ名前の Langfuse の text プロンプトから読み、説明は admin で入力していました。いまは、説明も本文も Langfuse のスキル（Skills）の `SKILL.md` から取ります。**この版をデプロイする前に**、いまの Agent Skills と同じ名前・同じラベルで、Langfuse の Skills にスキルを作ってください（`SKILL.md` の frontmatter の `name` はスキル名、`description` はそれまで admin に入れていた説明、本文はそれまでの text プロンプトの本文）。Langfuse は、版を作っただけでは `latest` しか付けません。Agent Skills のラベル（`production` など）を、作った版に付けてください。先にデプロイすると、Langfuse からスキルを取れないので、Companion の自動選択はスキルなしで答え（API は 200 で `skill` は `null`。スキルごとに error ログ）、スキルを指定した実行と Talk のシーンは 503 になります（§7）。古い text プロンプトは、デプロイを確かめるまで消さないでください（前の版へ戻すと、また text プロンプトから読みます）。デプロイの後、admin で各スキルを保存し直して、説明の写しを取り込みます（保存し直すまで、写しはそれまで admin に入れていた説明のままです）。migration `llm/0020` が変えるのは、項目の説明文と、説明を空で保存できるようにすることだけです（列もデータも変えないので、前の版へ戻すのはイメージだけで足ります。手順は [デプロイガイドの §7](../../../docs/deployment.md#7-ロールバック手順)）。

## 5. Langfuse プロンプト命名規約

Prompts のプロンプト名は Langfuse の text プロンプトの名前そのもの、スキル名は Langfuse のスキル（Skills）の名前そのものです（Django 側の別名はありません）。版はラベルで選びます。

| 用途 | 名前（Prompts のプロンプト名 = Langfuse のプロンプト名。スキル名 = Langfuse のスキル名） | 変数 |
|---|---|---|
| HN Agent Orchestrator system | `hn-agent-orchestrator` | なし |
| HN Agent Orchestrator user | `hn-agent-orchestrator-user` | あり（[HN Agent の README の「プロンプト管理」](../../features/hn_agent/README.md#プロンプト管理)） |
| HN Agent Detective system | `hn-agent-detective` | なし |
| HN Agent Detective user | `hn-agent-detective-user` | あり（同上） |
| HN Agent Devil's Advocate system | `hn-agent-devils-advocate` | なし |
| HN Agent Devil's Advocate user | `hn-agent-devils-advocate-user` | あり（同上） |
| HN Agent Security Responder system | `hn-agent-security-responder` | なし |
| HN Agent Security Responder user | `hn-agent-security-responder-user` | あり（同上） |
| Companion system | `companion-system` | なし（`{{x}}` は展開しない） |
| Talk 設定（`TalkSetting`）の system | 自由（migration `talk/0018` が作った Talk 設定は、旧プリセットのシステムプロンプトをそのまま使う） | なし（同上） |
| スキル（Agent Skills）の説明と本文 | スキル名そのもの（例: `good-morning`。Langfuse の Skills のスキル名で、text プロンプトではない。Prompts には登録しない） | なし（同上） |

HN Agent の system の 4 本は、migration `llm/0019` より前は Django 側の識別名に `-system` が付いていました（Langfuse 側には付かない。例: `hn-agent-orchestrator-system` → Langfuse は `hn-agent-orchestrator`）。`llm/0019` で Langfuse のプロンプト名に合わせました（§4 の「Prompts」）。

**投入方法の違いに注意してください。**

- **HN Agent の 8 本**は、Prompts には migration `langfuse/0002`（orchestrator / detective の 4 本）と `langfuse/0003`（devils_advocate / security_responder の 4 本）で自動投入されます（当時の `LangfusePromptRef`。名前は `llm/0019` で上の表の名前になる）。**本文は Langfuse に 8 本の text プロンプト（ラベル `production`）として作ってください。** 下書きは、その 2 本の migration の本文です（`0003` の orchestrator system は、3 ツールの判断基準を書いた版）。
- **Companion のシステムプロンプトは自動生成されません。** リポジトリを公開しているので本文を git に置かず、migration はありません。Langfuse に text プロンプト（`companion-system`）を作り、同じ名前とラベルで Prompts に登録してから `CompanionConfig.system_prompt` に割り当てます。
- **Talk 設定のシステムプロンプトも手動作成です**（migration はありません。`talk/0018` は既存のチャットのために Talk 設定を作りますが、システムプロンプトは旧プリセットのものをそのまま使います）。
- **スキル（Agent Skills）の本文は Prompts に登録しません。** Langfuse の Skills にスキル（`SKILL.md`）を作り、そのスキル名を admin の Agent Skills に登録します（`fetch_skill` でスキルのラベルの版を取る）。ラベルの使い分けは [Companion の README の「Langfuse プロンプトのラベル」](../../features/companion/README.md#langfuse-プロンプトのラベル)、登録の順序は [../../../docs/initial-setup.md](../../../docs/initial-setup.md) の 4-3・5-2・5-3 を参照してください。本文を text プロンプトに置いていた環境の切り替えは、§4 の「Agent Skills」の Note（text プロンプトからの切り替え）を参照してください。

いずれの場合も、Django 側にあるのは名前とラベル（と説明）だけで、本文は Langfuse にあります。Langfuse UI 上でバージョン管理・A/B テスト・`staging`/`production` ラベル切り替えができます。**フォールバックはないので、どれも Langfuse への登録が必要です。**

## 6. LLM の呼び出し方

LLM 呼び出しはすべて PydanticAI のエージェントで行います。エージェントは各機能のモジュールに定義し（`features/talk/llm_agents.py`、`features/hn_agent/orchestrator.py`、`features/hn_agent/agents/*.py`、`features/companion/agent.py`）、実行は `integrations/llm/runtime.py` を通します。モデル名も API キーもコードに書きません。

```python
from pydantic_ai import Agent

from features.hn_agent.models import HNAgentConfig
from integrations.langfuse.exceptions import PromptUnavailableError
from integrations.llm.config import get_llm_settings
from integrations.llm.exceptions import (
    LLMClientError,
    LLMConfigurationError,
    LLMOutputError,
    LLMTimeoutError,
)
from integrations.llm.prompts import resolve_prompt_text
from integrations.llm.runtime import run_agent_sync

# None を許すと、本文のない応答を再試行せず None として受け取れる
MY_AGENT = Agent(name="my-feature", output_type=str | None)

try:
    settings = get_llm_settings("orchestrator")  # admin のサービス設定を解決（DB を読む）
    config = HNAgentConfig.objects.get_active_config()  # 機能の設定（Prompts から選んだプロンプト）
    system_prompt = resolve_prompt_text(config.orchestrator_system_prompt)  # Langfuse から取る
    user_prompt = resolve_prompt_text(  # 変数を差し込む（渡していない {{x}} は残る）
        config.orchestrator_user_prompt, hn_id="123", title="記事のタイトル"
    )

    result = run_agent_sync(
        MY_AGENT, settings, user_prompt=user_prompt, instructions=system_prompt
    )
    text = result.output or ""
except LLMConfigurationError:
    ...  # サービス設定が無い、または is_active=False
except PromptUnavailableError:
    ...  # プロンプトを Langfuse から取れないか、空（フォールバックはない）
except LLMTimeoutError:
    ...  # timeout（既定 60 秒）か run_timeout の超過
except LLMOutputError:
    ...  # 応答が期待する形にならなかった（出力リトライ後も不正など）
except LLMClientError:
    ...  # 接続失敗・HTTP エラー（429 / 5xx など）・利用上限の超過
```

| 関数 | 用途 |
|---|---|
| `run_agent_sync(agent, settings, *, user_prompt, instructions, message_history, deps, usage_limits, max_tokens, retries, conversation_id, reasoning_effort, capabilities, run_timeout)` | 同期コードから実行する。Talk のタイトル、Orchestrator、Companion はこちら |
| `arun_agent(...)`（引数は同じ） | イベントループ上から `await` する。サブエージェントはこちら |
| `stream_text_sync(agent, settings, *, user_prompt, deps, message_history, max_tokens, conversation_id)` | 同期コードから実行し、本文の増分を順に返すジェネレータ。Talk のチャットはこちら |
| `open_model(settings)` | `AsyncOpenAI` を作って閉じる async context manager。接続はイベントループに属するので、実行ごとに作る |
| `translate_llm_errors()` | PydanticAI の例外を上の 3 種へ変換する。`RunCancelled` と `UserError` は変換しない |

- **`agent.run_sync` は使いません。** そちらでは `sync_to_async(thread_sensitive=True)` が呼び出し元スレッドに戻らず、別の DB 接続になります（トランザクション内のデータも見えません）。`run_agent_sync` は `asgiref.async_to_sync` で実行するので、ツール内の `sync_to_async` は呼び出し元スレッドで動きます。
- **ストリーミングは `stream_text_sync` を通します。** `Agent.run_stream_sync` の同期ブリッジは 1 本の長寿命タスクで実行全体を動かすので、OpenTelemetry のネストとキャンセルスコープが保たれます。呼び出し元スレッドのイベントループで動くので、同じスレッドで読み進めて閉じます（`AsyncOpenAI` も同じループで閉じます）。`close()` すると LiteLLM への HTTP 接続もその場で閉じます。`run_stream_sync` に `instructions` の引数がないので、system プロンプトはエージェントの動的 instructions（`deps` を返す関数）で渡します。増分は 50 ms 幅でまとめます。
- **イベントループ上で ORM に触れません。** async のツールやメソッドでは、ORM・HN/Tavily 取得・プロンプト解決を同期関数にまとめて `await sync_to_async(...)` で実行します（`features/hn_agent/agents/*.py` の `_prepare`）。同期のツールの中から `run_sync` は呼べないので、ツールは `async def` にします。
- **LiteLLM との送受信**: LiteLLM のモデル名は DB 上の任意の文字列なので、名前から推定されるプロファイルに送受信を左右させません（`_LITELLM_PROFILE`）。どのエイリアスでも、出力上限は `max_tokens`（`drop_params` で `max_completion_tokens` が黙って落ちるのを避ける）で送り、`response_format`・tools の `strict`・推論テキストの送り返し・system プロンプトへの追記やロールの変更はありません。応答本文は `<think>` などの文字列も含めてそのまま受け取ります。`service_name` と `environment` は `extra_body.metadata` に付与します。推論深度は `reasoning_effort` を指定したときだけ `reasoning_effort` で送ります（PydanticAI の `openai_reasoning_effort`。`None` と空文字は送りません。今は HN Agent の Orchestrator だけが指定します）。契約は `tests/integrations/llm/test_runtime.py` で固定しています。
- **本文のない応答**: 出力上限（`length`）やフィルター（`content_filter`）で本文がなくなった応答も例外にせず、本文なしとして扱います（`_TreatEmptyResponseAsFinished`）。`output_type` に `None` を許すエージェントはそのまま `None` を受け取り、再試行しません。`stream_text_sync` では増分なしで正常に終わります。
- **実行ごとの capability**: `run_agent_sync` / `arun_agent` の `capabilities` は `_TreatEmptyResponseAsFinished` の後ろに足すので、本文のない応答の扱いは変わりません。遅延しないものの指示は、実行の `instructions` より前の別の system メッセージになります。`defer_loading=True`（オンデマンド）のものは、system には一覧（PydanticAI の英語の定型文と id・説明）だけが載り、モデルが組み込みの `load_capability` ツールで読み込みます。このプロジェクトのプロファイル（`supports_inline_system_prompts=True`）では、読み込んだ指示は tool の結果の直後に会話途中の `role: system` メッセージとして送られます（tool の結果には入りません）。契約は `tests/integrations/llm/test_runtime.py` で固定しています。
- **トレーシング**: `apps.py` の `ready()` で `Agent.instrument_all(InstrumentationSettings())` を呼び、呼び出しは Langfuse の generation として記録されます（名前は `chat <model_alias>`）。設定は 1 つを共有します。引数なしの `instrument_all()` は実行のたびに設定を作り、MeterProvider が未設定の間は OpenTelemetry 側に Meter がたまり続けます。呼び出し側の関数は `@observe(name="talk/chat")` 等でトレースをまとめます（Sessions へのまとめ方は次の項目、スキルの利用状況の記録は下の「Langfuse の Skills の利用状況」）。`langfuse.openai` は import するだけで OpenAI SDK を書き換えて generation が二重になるので、使わないでください。
- **Langfuse の Sessions**: `session.id` を付けたトレースは、そのセッションにまとまります。付けるには、処理を共有の `langfuse_session`（`integrations/langfuse/client.py`。§2）の中で実行します。Talk のチャットはチャットセッションの UUID、Companion は `companion/<日本時間の日付>`（1 日に 1 つ。朝・夜の自動化などその日の実行をまとめる）です。Langfuse は `gen_ai.conversation.id` もセッションとして扱います。PydanticAI の既定は実行ごとの UUID でセッションが増え続けるので、`arun_agent` と `stream_text_sync` の `conversation_id` は省略時にサービス名とし、HN Agent は `hn-thread/<hn_id>` を渡して 1 スレッドの調査を 1 セッションにまとめます。`session.id` を伝播していれば（Talk のチャット・Companion）そちらが優先されます。
- **usage の内訳**: LiteLLM の `text_tokens` と `reasoning_tokens` は output の内数ですが、Langfuse は usage の全項目を足して total にします。二重に数えないよう、`_LiteLLMChatModel`（ストリーミングは `_LiteLLMStreamedResponse`）で内訳を除いています。計装はプロバイダーとの境界の usage を読むので、capability の `after_model_request` で書き換えても反映されません。
- **タイムアウト**: `LLMServiceConfig.timeout`（既定 60 秒）が OpenAI クライアントに渡ります。1 リクエストごとの上限で、コード側でハードコードしません。ツールを使う実行はリクエストを何度も送るので、合計に上限が要る呼び出し側は、`run_agent_sync` / `arun_agent` の `run_timeout`（秒。PydanticAI の `timeout=`）で実行全体の制限時間を指定します（省略時は制限なし。今は Companion だけが指定します）。過ぎると `LLMTimeoutError` です。モデルの応答待ちはその場で止まりますが、ツールが `sync_to_async` で動かしている同期処理は途中で止められないので、それが終わってから止まります。`stream_text_sync` には実行全体の制限はありません。
- **テスト**: 書き方は [../../../.claude/CLAUDE.md](../../../.claude/CLAUDE.md) の「LLM 呼び出しのテスト」を参照してください。

### Langfuse の Skills の利用状況

Langfuse の Skills の画面（Skills → スキル → Usage）には、スキルの版ごとに、モデルが使えた件数（Available）と読み込んだ件数（Loaded）が出ます。スキルを使う実行（Companion と、シーンのある Talk のチャット）は、そこに数えられる形でトレースに記録します。

- **使えるスキル（Available）**: モデルの実行を `langfuse_skill_usage`（§2）の中で行います。中の generation に、使えるスキルの一覧（スキル名と版の番号。属性 `langfuse.observation.skills_available`）が付きます。Langfuse は、generation に付いた一覧を Available と数えます。
- **読み込み（Loaded）**: スキルの本文をモデルに渡したことを、`SkillUsage.record_load`（§2）で記録します。Langfuse は、決まった名前のツールの観測（`loadSkill` など）が、スキル名を入力に持ち、使えるスキルの一覧が付いていて、出力があり、エラーなしで終わると、Loaded と数えます。PydanticAI の `load_capability` はツール名が固定で、その決まった名前に入っていないので、`loadSkill` の観測をこちらで記録しています。

| 経路 | 使えるスキル（Available） | 読み込み（Loaded） |
|---|---|---|
| Companion・自動選択 | 一覧に載せたスキル（設定で選んだ有効なスキルのうち、Langfuse から取れたもの） | モデルが `load_capability` で読み込んだスキル（読み込んだ順にすべて。実行が終わってから記録する） |
| Companion・スキルの指定 | 指定したスキル | 指定したスキル（モデルを実行する前に記録する） |
| Talk のチャット・シーンあり | シーンのスキル | シーンのスキル（ターンごとに 1 回。応答を流す前に記録する） |
| Talk のチャット・シーンなし | 記録しない | 記録しない |

- 記録する版の番号は、その実行（Talk ではそのターン）で本文を使った版のものです（`resolve_skill` が返した `LangfuseSkill`。§2 の `fetch_skill`）。
- **読み込みは、スキルの本文をモデルに渡したことです。** サーバーが本文を指示（system プロンプト）に入れる経路（Companion のスキルの指定・Talk のシーン）は、モデルを呼ぶ前に記録します。モデルの呼び出しが失敗しても（Talk では、応答を途中で停止しても）残ります。
- モデルが自分で読み込む経路（Companion の自動選択）は、実行が終わってから、読み込んだ分を記録します（実行の履歴から拾うため）。`loadSkill` の観測は、トレースの時間の並びでは最後の generation の後に出ます。セリフができる前に止まった実行（LLM の失敗・空の応答など）では記録しません。
- トレースでの出方は、[Companion の README の「トレース（Langfuse）」](../../features/companion/README.md#トレースlangfuse) と、[Talk の README の「内部挙動」](../../features/talk/README.md#内部挙動) の「シーンのスキルの記録（Langfuse）」（`talk/chat` のスパンに残すメタデータを含む）を参照してください。
- **generation の画面の「Requested / Not requested」は、Loaded の件数とは別です。** Langfuse の公式ドキュメントによると、generation のツール呼び出しから決まる表示です。モデルが呼ぶのは `load_capability` のままなので、読み込んだスキルも「Not requested」と出ることがあります（Loaded の件数には影響しません）。
- 使えるスキルが 1 つもない実行（Companion で、選んだ有効なスキルがないか、どれも Langfuse から取れないとき）では、一覧を送りません。
- 記録できなくても警告ログだけで、実行は続けます（§7）。
- 開発と本番は同じ Langfuse のプロジェクトなので（[Companion の README の「Langfuse プロンプトのラベル」](../../features/companion/README.md#langfuse-プロンプトのラベル)）、開発の実行も件数に入ります。
- 件数を読み返す公開 API はありません。Langfuse の画面で確かめます。
- 記録する形（一覧の属性、`loadSkill` の観測の入力・出力と位置）は `tests/integrations/llm/test_tracing.py` の `TestSkillUsageTrace` で固定しています。

## 7. フェイルソフト挙動

外部サービスが落ちても、できるだけ機能全体を止めない設計です。ただしプロンプトの本文（Langfuse）には代わりがないので、取れなければそのプロンプトを使う処理は止まります。

| 状況 | 挙動 |
|---|---|
| Prompts のプロンプト（HN Agent の 8 本、Companion・Talk 設定のシステムプロンプト）を Langfuse から取れない（`LANGFUSE_*` が未設定・届かない・そのラベルのプロンプトがない・Chat 型・`langfuse` を import できない）か、本文が空 | **フェイルソフトしません（フォールバックなし）。** `resolve_prompt_text` が `PromptUnavailableError` にする。Companion と Talk のチャットは LLM を呼ばずに 503（Talk はそのターン）。HN Agent は 8 本のどれかが取れなければ、LLM を呼ばずに調査を中断する（詳細は [HN Agent の README の「Orchestrator」](../../features/hn_agent/README.md#orchestratororchestratorpy)）。SDK のキャッシュに一度取れた本文があれば、取り直しに失敗しても古い本文で動き続ける |
| Agent Skill（Companion のスキル・Talk のシーン）の本文を Langfuse から取れない（届かない・そのラベルの版がない・`SKILL.md` の本文が返らない）か、空 | 使い方で分かれる（フォールバックなし）。**Companion の自動選択**は、そのスキルを error ログを出して一覧から外し、残りのスキルで続ける（[Companion の README の「スキル」](../../features/companion/README.md#スキル)）。**スキルを指定した実行と Talk のシーン**は、`PromptUnavailableError` で実行（Talk ではそのターン）を止め、API は 503。一度取れた本文があれば、取り直しに失敗しても前の本文で動き続ける（§2 の `fetch_skill`） |
| Langfuse への `session_id` 付与失敗 | 警告ログのみ。Talk のチャットも Companion の実行も継続 |
| Langfuse へのスキルの利用状況の記録失敗（使えるスキルの一覧の伝播・読み込みの記録・Talk のシーンのメタデータ） | 警告ログのみ。Talk のチャットも Companion の実行も継続（§6 の「Langfuse の Skills の利用状況」） |
| Companion の出力（セリフと使ったスキル）を Langfuse のスパンに記録できない | 警告ログのみ。実行は続け、API はセリフを返す（[Companion の README の「トレース（Langfuse）」](../../features/companion/README.md#トレースlangfuse)） |
| `LLMProviderConfig` の Virtual Key 未設定 | 環境変数 `LITELLM_MASTER_KEY` にフォールバック。それも未設定ならプレースホルダーのキーで送信し、認証の判断は LiteLLM Proxy に任せる |
| `LLMServiceConfig` が無い / `is_active=False` | `LLMConfigurationError`（**ここはフェイルソフトしません**。設定漏れは早期に顕在化させます） |

> **Note（pgvector）**: PostgreSQL の `vector` 拡張は migration `core/0002` で有効化され、`pgvector` パッケージも依存に残っています（過去のマイグレーションが import しているため）。ただし **現在 `VectorField` を持つモデルは 1 つもありません**。ベクトル検索機能は稼働していないので、拡張の存在をもって RAG が動いていると誤解しないでください。

## 8. 関連ドキュメント

| ドキュメント | 内容 |
|---|---|
| [../../features/hn_agent/README.md](../../features/hn_agent/README.md) | HN Agent の構成・`HNAgentConfig`・8 本のプロンプト割り当て |
| [../../features/talk/README.md](../../features/talk/README.md) | Talk 設定（システムプロンプトとシーン）・チャットセッション |
| [../../features/companion/README.md](../../features/companion/README.md) | Companion の `CompanionConfig`（Agent Skills から使うスキルを選ぶ）・スキルの一覧と読み込み（取れないスキルの扱い）・実行の流れと API・Langfuse プロンプトのラベル・`AgentSkill` を移す migration の戻し方 |
| [../../../docs/initial-setup.md](../../../docs/initial-setup.md) | 初回セットアップ手順（admin 設定・環境変数の投入順） |
| [../../README.md](../../README.md) | Django API 全体構成 |
