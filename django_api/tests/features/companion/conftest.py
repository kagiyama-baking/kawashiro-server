"""Companion のテストの共通フィクスチャ."""

import pytest


@pytest.fixture(autouse=True)
def langfuse_prompts(langfuse_prompts):
    """Langfuse のプロンプトの代役（tests/conftest.py）を、companion のテスト全部に使う.

    autouse なので、companion のテストは Langfuse へ出ない。入れていない名前・ラベルは
    SDK と同じく NotFoundError で取得に失敗する。システムプロンプトは、使うテストが入れる。
    """
    return langfuse_prompts


@pytest.fixture(autouse=True)
def langfuse_skills(langfuse_skills):
    """Langfuse のスキルの代役（tests/conftest.py）を、companion のテスト全部に使う.

    プロンプトと同じ代役のクライアントを使う。スキルの本文（SKILL.md）は、使うテストが入れる。
    """
    return langfuse_skills
