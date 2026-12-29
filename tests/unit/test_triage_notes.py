"""Explicação da triagem: trechos fiéis, limites declarados, usos reais."""

import json

import pytest

from app.triage.notes import breaking_lines, describe, find_usage, releases_for
from app.triage.rules import Update, parse_sources


def release(tag, body="Corrige um defeito pequeno", **extra):
    return {"tag_name": tag, "body": body, "html_url": f"https://x/{tag}", **extra}


def explain(old, new, *releases, name="x", source="acme/x", complete=True):
    return describe(Update(name, old, new), source, list(releases), complete=complete)


@pytest.mark.parametrize(
    "line",
    [
        "* Minimum supported Python version is now 3.10 (#3832)",  # httpx 0.29.0
        "`uvicorn` 0.55.0 supports Python 3.15 and drops Python 3.10.",
        "* 💥 Drop support for Python 3.10.",
        "* The deprecated `proxies` argument has now been removed.",
        "* The `cert` argument is now deprecated and will raise warnings.",
        "* **[BREAKING]** backport `x` to v6",
        "* feat(api)!: rename field",
    ],
)
def test_unmistakable_lines_are_found_outside_sections(line):
    assert len(breaking_lines(line)) == 1


@pytest.mark.parametrize(
    "line",
    [
        "* Remove unused image.",
        "* Update sponsors: remove Permit.io.",
        "* Fix memory leak",
        "This is not a breaking change.",
        "### No breaking changes\n\n* Fix memory leak",
        "```\nBREAKING: exemplo de código\n```",
    ],
)
def test_harmless_lines_are_ignored(line):
    assert breaking_lines(line) == []


def test_section_ends_at_the_next_heading_of_the_same_level():
    body = (
        "### Breaking changes\n\n- Change A ([#1](https://x))\n\n    detalhe\n\n"
        "#### Sub\n- Change B\n\n### Bug fixes\n\n- Fix C\n"
    )
    assert breaking_lines(body) == ["Change A", "Change B"]


def test_excerpt_keeps_code_exactly_as_written():
    body = "### Breaking Changes\n* **Remove** `**extra` and `<testsuite>` from `x`\n"
    assert breaking_lines(body) == ["Remove `**extra` and `<testsuite>` from `x`"]


def test_only_versions_between_old_and_new_are_read():
    bad = "* This is a breaking change"
    change = explain(
        "0.2.0", "0.4.0",
        release("0.5.0", bad), release("0.4.0", bad), release("0.3.0", bad),
        release("0.3.0rc1", bad), release("0.3.5", bad, prerelease=True),
        release("0.2.0", bad),
    )  # fmt: skip
    assert [e.version for e in change.excerpts] == ["0.4.0", "0.3.0"]


def test_single_number_means_the_whole_series():
    tags = ["v7.0.1", "v6.0.0", "v4.4.0", "v8.0.0"]
    change = explain("4", "7", *(release(t, "BREAKING: a mudança") for t in tags))
    assert [e.version for e in change.excerpts] == ["7.0.1", "6.0.0"]


def test_shared_repository_uses_only_the_tags_of_the_package():
    found = releases_for(
        Update("langchain-openai", "1.6.6", "1.7.3"),
        "langchain-ai/langchain",
        [
            release("langchain==1.7.0"),
            release("langchain-openai==1.7.3"),
            release("v1.7.1"),
        ],
    )
    assert list(found) == [(1, 7, 3)]


def test_repository_name_prefix_is_the_last_resort():
    tags = [release("apache-arrow-26.0.0"), release("outro-26.0.0")]
    update = Update("pyarrow", "25.0.1", "26.0.0")
    assert list(releases_for(update, "apache/arrow", tags)) == [(26, 0, 0)]


def test_missing_and_empty_notes_are_declared():
    assert "não encontrei notas" in explain("1.0", "2.0").summary
    pointer = explain("1.0", "2.0", release("2.0", "See https://docs.example/log for details."))
    assert "não dizem o que mudou; veja https://docs.example/log" in pointer.summary
    quiet = explain("1.0", "2.0", release("2.0", "* Fix memory leak"))
    assert "não achei menção" in quiet.summary and "não dizem" not in quiet.summary
    partial = explain("1.0", "3.0", release("2.0"), complete=False)
    assert "falta a nota da 3.0" in partial.summary
    assert "mais antigas que não li" in partial.summary
    assert "versão desconhecida" in explain("abcdef1", "abcdef2").summary


def test_limit_keeps_every_version_visible_and_names_the_hidden_ones():
    many = "### Breaking\n" + "".join(f"* item numero {i}\n" for i in range(12))
    change = explain("0.1", "0.3", release("0.3", many), release("0.2", "* BREAKING: y"))
    assert len(change.excerpts) == 8
    assert "0.2" in {e.version for e in change.excerpts}
    assert "há mais em 0.3" in change.summary


def test_sources_come_only_from_the_header():
    body = (
        "Bumps [a](https://github.com/acme/a) and [@s/b](https://github.com/acme/mono/tree/HEAD/b).\n"
        "<details>\n[a](https://github.com/evil/a)\n</details>"
    )
    assert parse_sources(body) == {"a": "acme/a", "@s/b": "acme/mono"}


def test_python_usage_reads_code_and_not_comments():
    notebook = {"cells": [{"cell_type": "code", "source": ["%pip x\n", "import yaml\n"]}]}
    files = {
        "tests/test_a.py": "import yaml\n",
        "app/a.py": '"""import yaml"""\n# import yaml\nimport os, yaml.nodes\n',
        "app/b.py": "import yamllint\nfrom .yaml import z\n",
        "n.ipynb": json.dumps(notebook),
    }
    used, usage = find_usage("PyYAML", "pip", files)
    assert used == ["app/a.py:3", "n.ipynb:1", "tests/test_a.py:1"]
    assert usage == "importado em 3 arquivo(s)"


@pytest.mark.parametrize(
    ("name", "ecosystem", "files", "expected"),
    [
        ("vite", "npm_and_yarn", {"v.ts": "import { a } from 'vite'"}, ["v.ts:1"]),
        ("vite", "npm_and_yarn", {"v.ts": "import a from 'vitest'"}, []),
        ("ruff", "uv", {"Makefile": "a:\n\truff check"}, ["Makefile:2"]),
        (
            "actions/checkout",
            "github_actions",
            {".github/workflows/ci.yml": "- uses: actions/checkout@v4"},
            [".github/workflows/ci.yml:1"],
        ),
        ("x", "cargo", {"a.py": "import x"}, []),
    ],
)
def test_usage_by_ecosystem(name, ecosystem, files, expected):
    used, usage = find_usage(name, ecosystem, files)
    assert used == expected and usage
