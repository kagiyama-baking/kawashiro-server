---
name: docs-sync
description: コード変更に伴うドキュメント更新チェック。コード・設定・CI・環境変数・API・adminモデルを変更した後、git commitを実行する前に必ず使用する。変更ファイル一覧から更新すべきドキュメントを対応マップで特定し、実態との乖離を同一ブランチ内で解消する。
---

# ドキュメント同期チェック

コード変更をコミットする前に、ドキュメントが実態から乖離しないかを確認するワークフロー。

## 原則（単一ソース原則 / SSOT）

- 各事実は「正」となるファイル1つにのみ書く。他ファイルからは相対リンクで参照する
- 既存の記述を見つけてもコピーせず、リンクを張る
- ドキュメント更新は、対応するコード変更と同じブランチ（可能なら同じコミット）に含める
- 「正」の一覧は `.claude/CLAUDE.md` の「ドキュメントマップ」を参照

## 手順

1. `git diff --name-only` と `git diff --cached --name-only`（コミット済み分を見るなら
   `git diff --name-only origin/develop...HEAD`）で変更ファイルを列挙する
2. 下の対応マップで、変更パターンに合致する「確認先ドキュメント」を特定する
3. 確認先の該当節を開き、変更後のコード実態と突合する（値・表の行・コマンド・図・リンク）
4. 乖離があればドキュメントを更新し、同じコミットに含める
5. どのパターンにも該当しなければ「更新不要」と判断してよい（下の条件参照）

## 対応マップ（変更ファイル → 更新を確認するドキュメント）

| 変更ファイルパターン | 確認先 |
|---|---|
| `django_api/django_api/settings.py`（環境変数の追加・既定値変更） | `django_api/.env.sample` + ルート `README.md` 環境変数表 |
| `django_api/django_api/settings.py`（INSTALLED_APPS・スロットリング・上限値） | `.claude/CLAUDE.md` リポジトリ構造 + `django_api/README.md` 機能一覧表 + 該当機能 README |
| `django_api/*/urls.py`・views の追加・削除 | `django_api/README.md` 機能一覧表 + 該当機能 README の API 表 |
| `django_api/integrations/` 配下の新アプリ追加 | `.claude/CLAUDE.md` リポジトリ構造 + `django_api/README.md` 機能一覧表 |
| `django_api/integrations/llm/`・`langfuse/`（モデル・admin・クライアント・config） | `django_api/integrations/llm/README.md`（3レイヤ表・admin 表（Prompts の `Prompt` 表・Agent Skills の `AgentSkill` 表を含む）・命名規約。`apps.py` の `verbose_name`（admin のグループ名「AI設定」）やモデルの表示名を変えたら、管理画面の経路を書いた `docs/initial-setup.md`・`django_api/README.md`・ルート `README.md`・各機能の README も。`fetch_skill` の取得・キャッシュの扱いを変えたら、§2 の `fetch_skill` の項（取得・キャッシュの正。期限などの値はここだけに書く）と §7 のほか、そこへリンクしている `django_api/features/companion/README.md` の「スキル」と `django_api/features/talk/README.md` の「チャットのプロンプト」も。Agent Skills の admin の説明の取り込み（`AgentSkillAdmin.save_model`）の扱いやメッセージを変えたら、Agent Skills の表の「説明」と `docs/initial-setup.md` の 5-2・5-3 も。`langfuse_session` の付与・失敗時の扱いを変えたら `django_api/features/talk/README.md` の「Langfuse Sessions 連携」と `django_api/features/companion/README.md` の「トレース（Langfuse）」も。`langfuse_skill_usage`・`SkillUsage.record_load` の記録する内容・失敗時の扱いを変えたら、§2 の両方の項と §6 の「Langfuse の Skills の利用状況」（利用状況の記録の正。経路ごとの表と Langfuse での数え方はここだけに書く）・§7 のほか、そこへリンクしている companion README の「トレース（Langfuse）」と talk README の「シーンのスキルの記録（Langfuse）」も。`resolve_skill`（`skills.py`）・`resolve_prompt_text`（`prompts.py`）の取り方を変えたら companion README の「スキル」「実行の流れ」と talk README の「チャットのプロンプト」、hn_agent README の各エージェントの処理も） |
| `django_api/features/talk/`（モデル・views・services） | `django_api/features/talk/README.md`（Talk 設定（TalkSetting）表・API 表・上限値。Talk 設定の項目や admin の経路を変えたら `docs/initial-setup.md` の 5-3 も。シーンのスキルの Langfuse への記録（`stream_chat_reply`）を変えたら「シーンのスキルの記録（Langfuse）」と、`django_api/integrations/llm/README.md` の §6 の「Langfuse の Skills の利用状況」の表も） |
| `django_api/features/media/views.py`（`MAX_*` 等の制限値） | `django_api/features/media/README.md` 制限値表 |
| `django_api/features/hn_agent/` | `django_api/features/hn_agent/README.md` |
| `django_api/features/companion/` | `django_api/features/companion/README.md`（`models.py` → CompanionConfig 表、`migrations/` → 「構成」（旧スキルを写す 0004 の規則は「旧 CompanionSkill からの移行」）、`admin.py` → 「管理画面」、`agent.py` → 「ツール」「応答の方針」、`skills.py` → 「スキル」（取れないスキルを一覧から外す扱いや、その error ログの文言を変えたら `django_api/integrations/llm/README.md` の §7・「Agent Skills」の Note と `docs/initial-setup.md` の 5-2 も）、`services.py` → 「実行の流れ」の各節（スキルの指定と自動選択・上限と再試行・トレース。Langfuse に伝える使えるスキルや、読み込みの記録を変えたら `django_api/integrations/llm/README.md` の §6 の「Langfuse の Skills の利用状況」の表も）、`serializers.py`・`views.py`・`throttling.py`・`urls.py` → 「API」（リクエスト・レスポンス・エラー・回数制限）、ファイルの増減 → 「構成」） |
| `django_api/integrations/tts/models.py`（`AbstractTTSSettings` の項目・`get_tts_options()`） | `django_api/features/talk/README.md`（Talk 設定の表の `tts_*` の行。項目・既定値の正で、Companion の表はここを参照する）+ `django_api/features/companion/README.md`（`tts_*` の行と `get_tts_options()` の説明） |
| `django_api/integrations/weather/` | `django_api/integrations/weather/README.md`（返す辞書の形を変えたら `django_api/features/companion/README.md` の「ツール」の `get_weather` も） |
| `django_api/integrations/holiday/`（日時情報のキー・祝日 API のタイムアウト） | `django_api/features/companion/README.md`（「ツール」の `get_datetime`） |
| `django_api/integrations/msgraph/outlook.py`（`get_calendar_events` の引数・取得範囲・返す予定の項目・タイムゾーン） | `django_api/features/companion/README.md`（「ツール」の `get_today_events`） |
| admin 設定モデルの migration（フィールド増減・seed 投入） | 該当 README + `docs/initial-setup.md` の投入手順 |
| `@shared_task` の追加・改名 | 該当機能 README + `docs/initial-setup.md`（PeriodicTask 登録名） |
| `management/commands/` の追加・変更 | 該当機能 README の運用節（開発ツールなら `docs/development.md`） |
| `docker-compose*.yml`（サービス・ポート・volumes・command） | ルート `README.md` サービス表・永続ディレクトリ + `docs/development.md` 起動パターン + `docs/deployment.md` |
| `*/Dockerfile`（ベースイメージ・ビルド引数） | ルート `README.md` 技術スタック + `docs/deployment.md`（sbv2 は `sbv2_api/README.md`） |
| `.github/workflows/**` | `docs/deployment.md` ワークフロー詳細・Secrets + `.claude/CLAUDE.md` CI 節 |
| `django_api/pyproject.toml`（pytest・ruff 設定・依存メジャー更新） | `.claude/CLAUDE.md` コマンド + `docs/development.md`（ruff は `.claude/skills/ruff-linter/SKILL.md` も） |
| `django_api/tests/` のディレクトリ追加 | `.claude/CLAUDE.md` テスト構成ツリー |
| `frontend/src/features/` の画面追加・削除、`App.tsx` のルート変更 | `frontend/README.md` 画面構成 + ルート `README.md` 機能紹介 |
| `frontend/package.json`（scripts・packageManager・主要依存） | `frontend/README.md` + `docs/development.md` |
| `frontend/nginx.conf` | `frontend/README.md`（media の上限に影響する場合は `django_api/features/media/README.md` も） |
| `sbv2_api/server.py`・`config.yml`・`Dockerfile` | `sbv2_api/README.md`（API・モデル配置・環境変数・GPU 切替） |
| `secrets/` の鍵ファイル追加・改名 | `docs/initial-setup.md`（MS Graph 節） |
| `.claude/loops/`・`.claude/skills/run-loop/`（ループの追加・段階・Checker・触らないパス・行の更新・予定タスクの指示文に関わる変更） | `docs/loops.md`（分担が変わるなら `docs/deployment.md` の責務境界の表も） |
| ドキュメントの新規追加・移動 | `.claude/CLAUDE.md` ドキュメントマップ + ルート `README.md` ドキュメントマップ + 本ファイルの対応マップ |

## ドキュメント更新不要と判断できる条件

以下**のみ**の変更はドキュメント更新不要:

- テストコード（`django_api/tests/`・`frontend/tests/`・`frontend/e2e/`・`sbv2_api/tests/`）のみの変更
- 外部仕様（API・設定・環境変数・制限値・コマンド）が変わらないリファクタリング
- `uv.lock` / `pnpm-lock.yaml` のみの更新
- コメント・docstring・型注釈のみの変更
- ドキュメント自体（`*.md`）の変更
- `.gitignore`・エディタ設定のみの変更

## 報告形式

チェック後、コミット前に以下いずれかを1行で報告する:

- `docs-sync: <ファイル> の <節> を更新（<理由>）`
- `docs-sync: 更新不要（<該当した不要条件>）`
