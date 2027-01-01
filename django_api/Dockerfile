FROM python:3.13-alpine AS base

# リアルタイムでログを見れるように環境変数を指定
ENV PYTHONUNBUFFERED=1

# セキュリティのため、OSパッケージを最新版にアップデート
# curlも追加（ヘルスチェック用）
# libheifも追加（HEIF/HEIC画像形式サポート用）
# OpenSSLパッケージを明示的にアップグレード（CVE-2025-15467, CVE-2025-69419対応）
# zlibを明示的にアップグレード（CVE-2026-22184対応）
# curl/libcurlは修正版以上を必須にする（CVE-2026-92392対応。未提供ならビルドを失敗させる）
# sqlite-libsも修正版以上を必須にする（Security Scan で HIGH 3件。未提供ならビルドを失敗させる）
# 次の修正版は、Alpine の aarch64 にまだ出ていないので必須にしない（必須にすると multi-arch の
# ビルドが arm64 で落ち、ほかの修正もリリースできなくなる）。下の apk upgrade がビルドのたびに
# その時点の最新版を入れるので、公開された後の最初のビルドで入る:
#   - sqlite-libs 3.54.1-r2（CVE-2026-154739, CVE-2026-154740。r1 は CVE-2026-119586 ほか。
#     aarch64 は 2026-12-20 のビルドで 3.54.1-r0 まで）
#   - busybox / busybox-binsh / ssl_client 1.38.0-r12（CVE-2026-124747。aarch64 は 1.38.0-r9 まで）
# 最低版を足すときは、x86_64 と aarch64 の両方のリポジトリに出ていることを先に確かめる
# ビルド時に --no-cache-filter=base を指定すると常に最新パッケージを取得
RUN apk update && \
    apk upgrade --no-cache && \
    apk add --no-cache \
        ca-certificates \
        tzdata \
        'curl>=8.23.0-r0' \
        'libcurl>=8.23.0-r0' \
        'sqlite-libs>=3.54.1-r0' \
        libheif \
        libpq \
        libcrypto3 \
        libssl3 \
        zlib && \
    rm -rf /var/cache/apk/*

# Djangoプロジェクトを置くディレクトリをコンテナ上に作成
RUN mkdir /django_api
WORKDIR /django_api

# pipを最新版にアップグレードしてからuvをインストール
# setuptools内の脆弱性を修正するため、ベンダー化されたパッケージを更新:
# - jaraco.context: GHSA-58pv-8j8x-9vj2 (6.1.0以上に更新)
# - wheel: CVE-2026-24049 (0.46.2以上に更新)
RUN pip install --no-cache-dir --upgrade pip setuptools 'wheel>=0.46.2' && \
    pip install --no-cache-dir uv && \
    SITE_PACKAGES=$(python -c "import site; print(site.getsitepackages()[0])") && \
    pip download --no-deps --dest /tmp jaraco.context>=6.1.0 && \
    pip download --no-deps --dest /tmp 'wheel>=0.46.2' && \
    cd "$SITE_PACKAGES/setuptools/_vendor" && \
    rm -rf jaraco.context-*.dist-info jaraco/context.py jaraco/context && \
    python -m zipfile -e /tmp/jaraco*.whl /tmp/jaraco_extract && \
    cp -r /tmp/jaraco_extract/jaraco/context jaraco/ && \
    cp -r /tmp/jaraco_extract/jaraco_context-*.dist-info . && \
    rm -rf wheel-*.dist-info wheel && \
    python -m zipfile -e /tmp/wheel*.whl /tmp/wheel_extract && \
    cp -r /tmp/wheel_extract/wheel . && \
    cp -r /tmp/wheel_extract/wheel-*.dist-info . && \
    rm -rf /tmp/jaraco* /tmp/wheel*

# Python依存関係をインストール（pyproject.tomlから）
# uv pip installでシステムPythonに直接インストール
# パッケージディレクトリが必要なため、先に作成
#
# 依存の導入が終わったら pip 自体も削除する。ランタイムに pip は不要な一方で、
# pip は _vendor に setuptools と msgpack を同梱しており（pip/_vendor/vendor.txt）、
# それが Trivy に CVE-2025-47273 / GHSA-6v7p-g79w-8964 として検出されてしまう。
# pip はすでに最新版のためアップグレードでは解消できず、削除が唯一の根本対処になる。
COPY pyproject.toml ./
RUN mkdir -p django_api core user integrations features health && \
    touch django_api/__init__.py core/__init__.py user/__init__.py integrations/__init__.py features/__init__.py health/__init__.py && \
    uv pip install --system --no-cache . && \
    uv pip install --system --no-cache pytest pytest-django pytest-cov pytest-mock && \
    pip uninstall -y uv && \
    rm -rf django_api core user integrations features health && \
    python -m pip uninstall -y pip && \
    rm -rf /usr/local/lib/python3.13/site-packages/pip \
           /usr/local/lib/python3.13/site-packages/pip-*.dist-info \
           /usr/local/bin/pip /usr/local/bin/pip3 /usr/local/bin/pip3.13

# アプリケーションを実行するためのユーザを作成する（先に作成）
RUN adduser -D -g django django && \
    chown -R django:django /django_api

# ユーザをrootから変更（ファイルコピー前に変更）
USER django

# 必要なアプリケーションファイルのみをコピー
# manage.pyと各アプリケーションディレクトリ
COPY --chown=django:django manage.py .
COPY --chown=django:django gunicorn.conf.py .
COPY --chown=django:django django_api ./django_api
COPY --chown=django:django core ./core
COPY --chown=django:django user ./user
COPY --chown=django:django integrations ./integrations
COPY --chown=django:django features ./features
COPY --chown=django:django health ./health

# セキュリティヘッダーを設定
ENV PYTHONDONTWRITEBYTECODE=1
