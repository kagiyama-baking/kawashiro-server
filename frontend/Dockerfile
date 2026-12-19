# 静的ファイルは CPU に依存しないため、Node.js はビルドホスト上で実行する。
# ARM64 向けイメージでも QEMU による Node.js 実行を避ける。
FROM --platform=$BUILDPLATFORM node:22-alpine AS build
RUN corepack enable
WORKDIR /app
COPY package.json pnpm-lock.yaml ./
# pnpm のバージョンは package.json の packageManager で固定する。
# 以前は pnpm@latest だったが、pnpm 11 から package.json の "pnpm" フィールドが
# 読まれなくなり onlyBuiltDependencies が無視され、msw のビルドスクリプトが
# 実行されないまま ERR_PNPM_IGNORED_BUILDS でビルドが落ちるようになった。
RUN corepack install && pnpm install --frozen-lockfile
COPY . .
RUN pnpm build

FROM nginx:alpine AS base
# build.yml の no-cache-filters: base で OS パッケージの更新を毎回実行する。
# nginx:alpine 同梱の curl/libcurl は修正版以上を必須にする
# （CVE-2026-92392 対応。リポジトリに未提供ならビルドを失敗させる）。
# libxml2 も同様に修正版以上を必須にする（CVE-2026-86144 対応）。
# busybox / busybox-binsh / ssl_client の修正版 1.37.0-r35（CVE-2026-38754, CVE-2026-124747）は、
# Alpine の aarch64 にまだ出ていない（1.37.0-r32 まで）ので必須にしない。必須にすると multi-arch の
# ビルドが arm64 で落ち、ほかの修正もリリースできなくなる。下の apk upgrade がビルドのたびに
# その時点の最新版を入れるので、公開された後の最初のビルドで入る。
# 最低版を足すときは、x86_64 と aarch64 の両方のリポジトリに出ていることを先に確かめる。
RUN apk upgrade --no-cache && \
    apk add --no-cache 'curl>=8.23.0-r0' 'libcurl>=8.23.0-r0' \
        'libxml2>=2.13.9-r3'
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
RUN chown -R nginx:nginx /var/cache/nginx /var/log/nginx /usr/share/nginx/html && \
    sed -i 's|/run/nginx.pid|/tmp/nginx.pid|g' /etc/nginx/nginx.conf
EXPOSE 80
USER nginx
