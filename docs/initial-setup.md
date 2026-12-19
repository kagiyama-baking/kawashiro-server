# 初期セットアップガイド

新規環境を立ち上げた直後に一度だけ行う、**スーパーユーザー作成 → 管理画面での設定投入 → 定期タスク登録**の手順です。設定どうしに外部キー依存があるため、**本ページの順序どおりに投入してください**。

## 1. 前提

- コンテナが起動済みであること（[../README.md](../README.md) / [./development.md](./development.md) を参照）
- マイグレーションは `django-api` コンテナの起動コマンドに含まれるため、手動実行は不要です（`docker-compose.yml` の `command` で `migrate` → `collectstatic` → `runserver` の順に実行）
- **`django_api/.env` に `ENCRYPTION_KEY` が設定されていること**

`ENCRYPTION_KEY` は DB に保存する機密情報（LiteLLM Virtual Key、MS Graph 秘密鍵、Slack Webhook URL、Tavily API キー）の暗号化に使われます。**32 文字未満または未設定の場合、これらの項目を保存・読み出しした時点で `ValueError` になります**（`django_api/core/encryption.py`）。

```bash
openssl rand -base64 32   # 生成例
```

> **Warning:** `ENCRYPTION_KEY` を後から変更すると、暗号化済みの既存レコードは復号できなくなります。値は初回に決めて固定してください。

## 2. スーパーユーザー作成

```bash
docker compose exec django-api python manage.py createsuperuser
```

ユーザーモデルは `USERNAME_FIELD = "email"` のため、ユーザー名ではなく**メールアドレス**を入力します（`django_api/core/models.py`）。

作成後、`http://localhost:8000/admin/` にログインできることを確認してください。

## 3. 管理画面の構成

管理画面のアプリ表示順は `django_api/core/apps.py` の `ADMIN_APP_ORDER` で 3 グループに整列されています。

| グループ | 表示されるアプリ | 役割 |
|---|---|---|
| システム設定 | Core / 認証と認可 / 認証トークン | ユーザー、グループ、API トークンの管理 |
| 外部サービス設定 | Microsoft 365 / Slack / Tavily / Celery | 外部 API の資格情報と定期タスクのスケジュール |
| AI ツール設定 | AI設定 / HackerNews Agent / Companion / Talk | LLM の割り当て・プロンプト（Prompts）・スキル（Agent Skills）と、各機能の設定 |

「Celery」は `django-celery-beat` の表示名を変更したもので、定期タスク・インターバル・Cron スケジュール・時刻指定を扱います（太陽イベントは未使用のため非表示）。

## 4. AI 基盤の設定

### 4-1. LLM設定（`LLMProviderConfig`）

「AI ツール設定 → AI設定 → LLM設定」から作成します。モデルエイリアスと認証キーの組で、複数のサービス設定から共有されます。

| 項目 | 説明 |
|---|---|
| 設定名 | 一意な識別名（例: `Kimi K2.5 本番`） |
| モデルエイリアス | LiteLLM Proxy の `model_name`（例: `bedrock/moonshotai.kimi-k2.5`） |
| Virtual Key | LiteLLM Virtual Key（暗号化保存）。**空のままにすると環境変数 `LITELLM_MASTER_KEY` が使われます** |

一覧の「Virtual Key」列で設定済みかどうかを確認できます。入力欄はパスワード形式で、保存済みの値は再表示されません（変更時のみ入力）。

### 4-2. サービス設定（`LLMServiceConfig`）

「AI ツール設定 → AI設定 → サービス設定」で、どのサービスがどの LLM設定を使うかを割り当てます。サービス名は 6 種で、それぞれ 1 レコードのみ登録できます。

| サービス名 | 用途 |
|---|---|
| HN Agent Orchestrator | HN Agent の司令塔 |
| HN Agent Detective | スレッドの分析 |
| HN Agent Devil's Advocate | 反論・批判的検証 |
| HN Agent Security Responder | セキュリティ観点の応答 |
| Talk | Talk のチャット（`/talk/`） |
| Companion | Companion エージェント（発話に合うスキルを選んでセリフを生成） |

`LLM設定` は必須の外部キー（`on_delete=PROTECT`）なので、**手順 4-1 を先に済ませてください**。`タイムアウト（秒）` の既定は 60、`有効` の既定は ON です。

> **Note:** `devils_advocate` / `security_responder` の 2 件は、マイグレーション `integrations/llm/migrations/0012_add_new_agent_service_choices.py` により、**既存の `detective` 設定を雛形として `is_active=False` で自動複製されます**（`detective` が存在する場合のみ）。新規環境で `detective` を未作成のままマイグレートした場合は自動生成されないため、6 件すべてを手動で作成します。自動生成された 2 件を使う場合は、管理画面で「有効」にチェックを入れ、必要ならプロバイダーを差し替えてください。`companion` の自動複製（マイグレーション `llm/0013`）は [LLM の README の §4（サービス設定）](../django_api/integrations/llm/README.md#サービス設定llmserviceconfig) を参照してください。

### 4-3. Prompts（`Prompt`）

「AI ツール設定 → AI設定 → Prompts」で、各機能の設定が使うプロンプトを登録します（全エージェントで共有し、各機能の設定がここから選びます）。本文は Langfuse にあり、ここに登録するのは名前とラベルだけです。**フォールバックはないので、Langfuse（環境変数 `LANGFUSE_*`）が必要です。**

| 項目 | 説明 |
|---|---|
| プロンプト名 | 本文を取る Langfuse の text プロンプトの名前そのもの（例: `companion-system`）。一意 |
| ラベル | 本文を取る Langfuse のプロンプトのラベル（既定 `production`） |
| 説明 | 用途の説明（任意） |

**HN Agent 用の 8 本は Prompts に自動投入済みです**（`integrations/langfuse/migrations/0002_seed_default_refs.py` と `0003_seed_new_agent_refs.py`）。管理画面では**存在確認だけ**で構いません。

`hn-agent-orchestrator` / `hn-agent-orchestrator-user`、`hn-agent-detective` / `hn-agent-detective-user`、`hn-agent-devils-advocate` / `hn-agent-devils-advocate-user`、`hn-agent-security-responder` / `hn-agent-security-responder-user`

**本文は、Langfuse にこの 8 本の text プロンプト（ラベル `production`）を作ってください。** 下書きには、上の 2 本の migration の本文（`*_PROMPT` の定数。Orchestrator の system は `0003` の `ORCHESTRATOR_SYSTEM_PROMPT_V2`）を使えます。user の 4 本には変数（`{{title}}` など。一覧は [HN Agent の README の「プロンプト管理」](../django_api/features/hn_agent/README.md#プロンプト管理)）を書きます。Langfuse にないと、HN Agent の調査は LLM を呼ばずに止まります。

**Companion 用（システムプロンプトの `companion-system` 1 本）と Talk 設定用（チャットのシステムプロンプト）は自動生成されません。** スキル（Companion のスキル・Talk のシーン）の本文は Prompts に登録しません。作り方は手順 5-2（Companion）と 5-3（Talk 設定）を参照してください。

LLM 設定の詳細は [../django_api/integrations/llm/README.md](../django_api/integrations/llm/README.md) を参照してください。

## 5. 機能の設定

### 5-1. HN Agent 設定（`HNAgentConfig`）

| 項目 | 既定値 | 説明 |
|---|---|---|
| 有効 | OFF | **有効にできるのは 1 件のみ**（保存時に他が自動で無効化されます） |
| 推論深度 | `low` | Orchestrator の推論深度として LiteLLM へ送られます（送り方は [HN Agent README](../django_api/features/hn_agent/README.md)）。モデルが非対応なら、Proxy で `drop_params` が有効な場合は LiteLLM が捨てます。エラーになるなら「無効」を選択 |
| スコア閾値 | 100 | 調査をトリガーするスコア |
| 速度閾値 | 50.0 | 調査をトリガーするスコア上昇速度（ポイント/時間） |
| ポーリング間隔（秒） | 600 | 最低 60。**実行スケジュールは制御しません**（手順 7 参照） |
| フロントページ取得件数 | 30 | Algolia API 経由で最大 1000 件程度まで指定可 |

加えて、**8 本のプロンプトを外部キーで選択します**（Orchestrator / Detective / Devil's Advocate / Security Responder × システム / ユーザー）。手順 4-3 で確認した自動投入済みのレコードをそのまま選べます（本文は手順 4-3 で Langfuse に作ったもの）。入力後、「有効」にチェックを入れて保存してください。

### 5-2. Companion 設定（`CompanionConfig`）

システムプロンプト 1 本と、用途ごとのスキル（本文は Langfuse）を登録します。項目の意味と入力チェックは [Companion の README](../django_api/features/companion/README.md) を参照してください。

1. **サービス設定の `Companion` を有効にする** — 「AI ツール設定 → AI設定 → サービス設定」で、マイグレーション `llm/0013` が `talk` から無効の状態で複製した行に「有効」のチェックを入れます（行がなければ手順 4-2 で作成）
2. **Langfuse にシステムプロンプトとスキルを作る** — システムプロンプトは text プロンプト（`companion-system`）、スキルは Skills にスキル（`SKILL.md`。手順は frontmatter の後ろの本文に書く）として作ります（名前は自由。例: `good-morning`。この名前がそのままスキル名になるので、英小文字・数字・ハイフンの 64 字以内にします）。`SKILL.md` の frontmatter の `description` には、どんな発話のときに使うスキルかを書きます（モデルはこれを読んでスキルを選ぶ。例: 朝のあいさつ。「おはよう」など）。Skills が画面に出ない Langfuse は、先に更新します。付けるラベルは [Companion の README](../django_api/features/companion/README.md#langfuse-プロンプトのラベル) の規則に従います（開発と本番で Langfuse を共有しているため）
3. **システムプロンプトを Prompts に登録する**（手順 4-3）— 登録するのは `companion-system` の 1 本だけです。プロンプト名を `companion-system`（手順 2 のプロンプト名そのもの）にし、ラベルは手順 2 で付けたものにします。スキルは Prompts に登録しません（手順 4 で Agent Skills に登録し、スキル名と同じ名前の Langfuse のスキルを直接引きます）
4. **スキルを登録する** — 「AI ツール設定 → AI設定 → Agent Skills」（全エージェントで共有するスキルの登録先）から、スキルごとに名前（手順 2 のスキル名そのもの）・ラベル（手順 2 で付けたもの。既定は `production`）・有効を入れて保存します。説明は入力しません（保存のときに Langfuse のスキルから取り込みます。「Langfuse から説明を取り込めませんでした」と出たら、名前とラベルが手順 2 と合っているか確かめます）。一覧の名前とラベルが、手順 2 のスキルの名前とラベルに合っていることを確かめます
5. **Companion 設定を作る** — 「AI ツール設定 → Companion → Companion 設定」から、`システムプロンプト` に手順 3 の `companion-system` を選び、「スキル」で手順 4 のスキルを選んで保存します
6. **有効にする** — 一覧のアクション「選択した設定を有効にする」を使うか、「有効」にチェックを入れて保存します（有効にできるのは 1 件だけで、ほかは自動で無効になります）
7. **API で確かめる** — トークン（手順 9 の 4 で取得）を付けて発話を送り、セリフ（`text`）と使ったスキル（`skill`）が返ることを確かめます。503 なら、有効な設定・サービス設定・システムプロンプトの本文（Langfuse のプロンプト名とラベル）のどれかが足りません（手順 1〜6）。200 で `skill` が `null` のままなら、まず django-api のログに error（`スキルを使えないので、一覧から外します`）が出ていないかを確かめます。出ていれば、そのスキルを Langfuse から取れていません（Langfuse のスキル名とラベルを手順 2・4 と合わせる）。出ていなければ、スキルが設定で選ばれていて、有効かを確かめます（手順 4・5）。どれも合っていれば、モデルがスキルを読み込まなかっただけです（[Companion の README の「スキルの指定と自動選択」](../django_api/features/companion/README.md#スキルの指定と自動選択)）。`skill` を指定して 400 なら、そのスキルが設定で選ばれていて、有効かを確かめます（手順 4・5）。`skill` を指定したときだけ 503 になるなら、そのスキルを Langfuse から取れていません（手順 2・4）。ステータスの意味は [Companion の README の「API」](../django_api/features/companion/README.md#api) を参照してください

   ```bash
   curl -X POST http://localhost:8000/companion/run/ \
     -H "Authorization: Token YOUR_TOKEN" \
     -H "Content-Type: application/json" \
     -d '{"prompt": "おはよう"}'
   # => {"text": "おはようございます。...", "skill": "good-morning", "audio_data": null, "audio_format": null}
   ```

> **Note:** スキルの本文を Langfuse の text プロンプトに置いていた版から上げる環境は、デプロイの前に Langfuse の Skills へスキルを作ります（Talk のシーンも同じ）。手順は [LLM の README の「Agent Skills」の Note（text プロンプトからの切り替え）](../django_api/integrations/llm/README.md#agent-skillsagentskill) を参照してください。

### 5-3. Talk 設定（`TalkSetting`）

フロントの Talk（チャット）で選ぶ設定です。システムプロンプト 1 本と、選べるシーン（本文は Langfuse。Agent Skills に登録）を持ちます。**複数を有効にできます。** 項目の意味は [Talk の README の「Talk 設定」](../django_api/features/talk/README.md#talk-設定talksettingリファレンス) を参照してください。

1. **サービス設定の `Talk` が有効なことを確かめる** — 「AI ツール設定 → AI設定 → サービス設定」の `Talk`（なければ手順 4-2 で作成）
2. **Langfuse にシステムプロンプトとシーンを作る** — チャットのシステムプロンプト（text プロンプト。変数は展開しないので書かない）と、シーンごとのスキル（Skills の `SKILL.md`。名前は自由。例: `talk-scene-cafe`。この名前がそのままスキル名になるので、英小文字・数字・ハイフンの 64 字以内）。シーンの本文はツールを前提にしません。ラベルの付け方は Companion と同じです（[Companion の README](../django_api/features/companion/README.md#langfuse-プロンプトのラベル)）
3. **システムプロンプトを Prompts に登録する**（手順 4-3）— プロンプト名を手順 2 のプロンプト名そのものにし、ラベルは手順 2 で付けたものにします。シーンの本文は Prompts に登録しません
4. **シーンを Agent Skills に登録する** — 「AI ツール設定 → AI設定 → Agent Skills」から、名前（手順 2 のスキル名そのもの）・ラベル・有効を入れて保存します。説明（フロントの Talk の選択肢に出る、人が読む短い文。例: 「カフェで向かい合って話す場面」）は、手順 2 の `SKILL.md` の frontmatter の `description` に書いておくと、保存のときに取り込まれます
5. **Talk 設定を作る** — 「AI ツール設定 → Talk → Talk 設定」から、名前（フロントの選択肢に出る）・システムプロンプト（手順 3）・シーン（手順 4 のスキル。なくてもよい）・音声を入れて保存します。「有効」は既定で ON です
6. **確かめる** — `GET /talk/settings/`（手順 9 の 5）に設定とシーンが出ることを確かめ、フロントの Talk で設定とシーンを選んで話します。送信が 503 なら、サービス設定 `Talk`・システムプロンプト・シーンの本文（Langfuse のプロンプト名・スキル名とラベル）のどれかが足りません（手順 1〜4）

> **Note:** 旧プリセット（旧会話生成設定）で作ったチャットがある環境では、migration `talk/0018` が、使われていたプリセットごとに Talk 設定を自動で作り（名前はプリセットの表示名）、そのチャットを紐づけます。名前を整えたり、使わない設定を無効にしたりしてください（規則は [Talk の README](../django_api/features/talk/README.md#talk-設定talksettingリファレンス)）。プリセットそのものは、その後の `talk/0019` で消えます。

## 6. 外部サービスの設定

**使う機能のぶんだけ**設定します。3 つとも「有効にできるのは 1 件のみ」という制約があり、一覧画面のアクション「選択した設定を有効にする」からも切り替えられます（複数選択するとエラーになります）。

### 6-1. Microsoft Graph API 設定（`MSGraphConfig`）— OneDrive / Outlook 連携

証明書認証を使います。`テナント ID` / `クライアント ID` / `証明書サムプリント` / `対象ユーザー`（メールアドレス）に加え、**PEM 形式の秘密鍵**をテキストエリアに貼り付けます（暗号化保存。空のままなら既存の値を保持）。

> **Note:** リポジトリ直下の `secrets/django_api_graph_key.pem` は、**ここに貼り付ける PEM 秘密鍵のローカル置き場**です。`secrets/.gitignore` が `*` を指定しているため Git には追跡されず、Docker Compose にもマウントされません。アプリが読むのは DB に暗号化保存された値だけで、このファイルパスを参照する処理はありません。

### 6-2. Slack 通知設定（`SlackConfig`）— HN Agent のレポート送信先

`設定名` と Incoming Webhook URL（暗号化保存）を入力し、「有効」にします。未設定でも HN Agent は動作しますが、通知はスキップされます（ログに「Slack Webhook URLが未設定のため通知をスキップ」が出ます）。

### 6-3. Tavily API 設定（`TavilyConfig`）— Web 検索

`設定名`、API キー（暗号化保存）、`タイムアウト（秒）`（既定 30）を入力し、「有効」にします。

## 7. 定期実行の登録

HN Agent の定期実行は **`django-celery-beat` の定期タスクだけがトリガー**です。「外部サービス設定 → Celery」から登録します。

> **Note（罠）:** `HNAgentConfig.ポーリング間隔（秒）` は**実行スケジュールを制御しません**。ここを 600 秒にしても、定期タスクを登録しなければポーリングは一度も動きません。逆に、定期タスクを 5 分間隔で登録すれば 5 分ごとに実行されます。実際の間隔は必ず定期タスク側で設定してください。

1. **スケジュールを先に作る** — 「インターバル」で `10 分` のように作るか、「Cron スケジュール」で時刻を指定します（Cron のタイムゾーン既定は UTC）
2. **「定期タスク」を追加する** — 以下の 2 件を登録します

| タスク関数 | 用途 | キーワード引数（省略時の既定） |
|---|---|---|
| `hn_agent.poll_front_page` | HN フロントページを取得し、閾値超過スレッドを調査 | `{"auto_investigate": true}` |
| `hn_agent.cleanup_old_snapshots` | 古いスナップショットを削除 | `{"days": 90}` |

3. `タスク名` は任意の識別名、`タスク関数` に上表の文字列を入力し、`インターバル` または `Cron スケジュール` の**どちらか一方だけ**を選びます
4. 引数を既定値のまま使う場合、`キーワード引数` は空で構いません。変更する場合は JSON で入力します（例: `{"auto_investigate": false}`）
5. `有効` にチェックを入れて保存します

スケジューラは `celery-beat` コンテナが `DatabaseScheduler` で読み込むため、登録後の再起動は不要です。

## 8. 音声合成モデルの配置

TTS を使う場合は、Style-BERT-VITS2 のモデルファイルを配置します。手順は [../sbv2_api/README.md](../sbv2_api/README.md) を参照してください。

## 9. 動作確認チェックリスト

```bash
# 1. ヘルスチェック（認証不要）→ {"status":"ok"}
curl http://localhost:8000/health/

# 2. API ドキュメントが開くこと
open http://localhost:8000/swagger/

# 3. 管理画面にログインできること
open http://localhost:8000/admin/

# 4. トークン取得（email と password。username ではない）
curl -X POST http://localhost:8000/user/token/ \
  -H "Content-Type: application/json" \
  -d '{"email": "admin@example.com", "password": "YOUR_PASSWORD"}'

# 5. Talk 設定の一覧（Token 認証）。有効な設定と選べるシーンが返る
curl http://localhost:8000/talk/settings/ \
  -H "Authorization: Token YOUR_TOKEN"

# 6. HN Agent の一括実行（スーパーユーザーのトークンが必要）
curl -X POST http://localhost:8000/hn-agent/run-all/ \
  -H "Authorization: Token YOUR_SUPERUSER_TOKEN"
```

- `/hn-agent/` 配下はすべて `IsAdminUser` のため、**スーパーユーザーのトークン**を使ってください。一般ユーザーのトークンでは 403 になります
- **Slack 通知の確認**は専用エンドポイントがないため、上記 6 の一括実行で閾値を超えたスレッドが調査されたときに、対象チャンネルへ投稿が届くかどうかで確認します。届かない場合は `docker compose logs -f celery-worker django-api` に Slack 関連の警告が出ていないか確認してください
- 定期実行の確認は、管理画面の「定期タスク」一覧で `最終実行日時` と `累計実行回数` が増えることで判断できます
