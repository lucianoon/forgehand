"""`forgehand init`: rascunhos locais, sem API e sem executar o repositório."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import httpx
import pytest

from app.cli import main
from app.factory.scaffold import ScaffoldError, build_scaffold, detect_provider
from app.infrastructure.settings import Settings
from app.models.build import BuildProfile


def _no_network(request: httpx.Request) -> httpx.Response:
    raise AssertionError("init não pode acessar a API")


def _init(*argv: str) -> int:
    return main(["init", *argv], transport=httpx.MockTransport(_no_network))


def _python_repo(root: Path) -> None:
    (root / "pyproject.toml").write_text(
        '[project]\nname = "demo"\n[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'
        "[tool.ruff]\nline-length = 88\n",
        encoding="utf-8",
    )
    (root / "tests").mkdir()


def test_python_repository_gets_valid_config_and_profile(tmp_path, capsys) -> None:
    _python_repo(tmp_path)

    assert _init("--path", str(tmp_path)) == 0

    config = tomllib.loads((tmp_path / "forgehand.toml").read_text(encoding="utf-8"))
    assert config["pytest_validation_command"] == "python -m pytest -q"
    assert config["ruff_validation_command"] == "ruff check ."
    assert "mypy_validation_command" not in config
    assert set(config) <= set(Settings.model_fields)

    profiles = json.loads((tmp_path / "forgehand.profile.json").read_text(encoding="utf-8"))
    (name, definition), = profiles.items()
    profile = BuildProfile.model_validate({"name": name, **definition})
    assert profile.ecosystem == "python"
    assert [phase.name.value for phase in profile.phases] == ["build", "test", "lint"]
    # O servidor aceita exatamente o que foi gravado.
    settings = Settings(factory_build_profiles_json=json.dumps(profiles))
    assert name in settings.factory_build_profiles
    assert "imagem" in capsys.readouterr().err


def test_node_repository_uses_node_phases(tmp_path) -> None:
    (tmp_path / "package.json").write_text(
        json.dumps({"name": "demo", "main": "index.cjs", "scripts": {"test": "jest"}}),
        encoding="utf-8",
    )
    (tmp_path / "index.cjs").write_text("module.exports = {};\n", encoding="utf-8")

    scaffold = build_scaffold(tmp_path)

    assert scaffold.ecosystem == "node"
    definition = json.loads(scaffold.profile_json)[scaffold.profile_name]
    assert [phase["argv"] for phase in definition["phases"]] == [
        ["/usr/local/bin/node", "--check", "index.cjs"],
        ["/usr/local/bin/node", "--test"],
    ]
    assert any("script `test`" in note for note in scaffold.notes)
    assert "validation_command" not in scaffold.config_toml


def test_existing_files_are_preserved_without_force(tmp_path, capsys) -> None:
    _python_repo(tmp_path)
    (tmp_path / "forgehand.toml").write_text("# do operador\n", encoding="utf-8")

    assert _init("--path", str(tmp_path)) == 2
    assert (tmp_path / "forgehand.toml").read_text(encoding="utf-8") == "# do operador\n"
    assert not (tmp_path / "forgehand.profile.json").exists()
    assert "--force" in capsys.readouterr().err

    assert _init("--path", str(tmp_path), "--force") == 0
    assert "llm_provider_backend" in (tmp_path / "forgehand.toml").read_text(encoding="utf-8")


def test_print_writes_nothing(tmp_path, capsys) -> None:
    _python_repo(tmp_path)

    assert _init("--path", str(tmp_path), "--print") == 0

    assert sorted(path.name for path in tmp_path.iterdir()) == ["pyproject.toml", "tests"]
    out = capsys.readouterr().out
    assert "# forgehand.toml" in out and "@sha256:" in out


def test_ambiguous_or_missing_manifest_is_refused(tmp_path, capsys) -> None:
    assert _init("--path", str(tmp_path)) == 2
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")
    (tmp_path / "package.json").write_text("{}", encoding="utf-8")
    assert _init("--path", str(tmp_path)) == 2
    assert "--ecosystem" in capsys.readouterr().err
    assert _init("--path", str(tmp_path), "--ecosystem", "node", "--print") == 0


def test_invalid_manifest_is_reported_without_traceback(tmp_path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project\n", encoding="utf-8")
    with pytest.raises(ScaffoldError):
        build_scaffold(tmp_path)
    assert _init("--path", str(tmp_path)) == 2


def test_provider_follows_the_key_present_in_the_environment() -> None:
    assert detect_provider({}) == "openrouter"
    assert detect_provider({"ANTHROPIC_API_KEY": "x"}) == "anthropic"
    assert detect_provider({"OPENAI_API_KEY": "x", "ANTHROPIC_API_KEY": " "}) == "openai"


def test_profile_name_comes_from_the_directory_even_for_relative_paths(tmp_path, monkeypatch) -> None:
    repo = tmp_path / "Loja Pedidos"
    repo.mkdir()
    _python_repo(repo)
    monkeypatch.chdir(repo)

    assert build_scaffold(Path(".")).profile_name == "loja-pedidos-python"
