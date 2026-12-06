"""Rascunhos de configuração gerados por `forgehand init`.

Só lê manifestos como texto: nada do repositório é importado ou executado. O
perfil de build produzido é uma proposta para o operador revisar; ele continua
sendo configuração administrada e nunca é carregado a partir do checkout.
"""

from __future__ import annotations

import json
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from app.models.build import BuildProfile

Ecosystem = Literal["python", "node"]

MAX_MANIFEST_BYTES = 128 * 1024
CONFIG_FILENAME = "forgehand.toml"
PROFILE_FILENAME = "forgehand.profile.json"

# Mesmos digests fixados que a CI baixa para os testes do sandbox.
DEFAULT_IMAGES: dict[Ecosystem, str] = {
    "python": "python@sha256:78387bc3881b8273120a12ebe6c1ab22b018ccc2c9adf565ae1ac9b536e184ea",
    "node": "node@sha256:83f487e0a63425e5b4d146fb5e5be574bcbe1b7b843d3ebafdd95eaf7767a7e5",
}
_PROVIDER_KEYS: tuple[tuple[str, str], ...] = (
    ("OPENROUTER_API_KEY", "openrouter"),
    ("ANTHROPIC_API_KEY", "anthropic"),
    ("OPENAI_API_KEY", "openai"),
)
_PYTHON = "/usr/local/bin/python"
_NODE = "/usr/local/bin/node"


class ScaffoldError(ValueError):
    """O diretório não permite gerar um rascunho seguro."""


@dataclass(frozen=True)
class Scaffold:
    ecosystem: Ecosystem
    profile_name: str
    config_toml: str
    profile_json: str
    notes: list[str] = field(default_factory=list)


def _read_manifest(path: Path) -> str | None:
    if path.is_symlink() or not path.is_file():
        return None
    if path.stat().st_size > MAX_MANIFEST_BYTES:
        raise ScaffoldError(f"{path.name} excede {MAX_MANIFEST_BYTES} bytes.")
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ScaffoldError(f"não foi possível ler {path.name}.") from error


def _has_dir(root: Path, name: str) -> bool:
    candidate = root / name
    return candidate.is_dir() and not candidate.is_symlink()


def _python_tools(manifest: str, root: Path) -> set[str]:
    try:
        data = tomllib.loads(manifest)
    except tomllib.TOMLDecodeError as error:
        raise ScaffoldError("pyproject.toml não é um TOML válido.") from error
    declared = json.dumps(data, default=str).lower()
    tools = {tool for tool in ("pytest", "ruff", "mypy") if tool in declared}
    for filename, tool in (("pytest.ini", "pytest"), ("ruff.toml", "ruff"), ("mypy.ini", "mypy")):
        if (root / filename).is_file():
            tools.add(tool)
    return tools


def _python_phases(tools: set[str], root: Path, notes: list[str]) -> list[dict[str, Any]]:
    phases: list[dict[str, Any]] = [
        {"name": "build", "argv": [_PYTHON, "-m", "compileall", "-q", "."]}
    ]
    has_tests = _has_dir(root, "tests")
    if "pytest" in tools:
        phases.append({"name": "test", "argv": [_PYTHON, "-m", "pytest", "-q"]})
    elif has_tests:
        phases.append({"name": "test", "argv": [_PYTHON, "-m", "unittest", "discover", "-s", "tests"]})
    else:
        notes.append("Nenhum teste detectado: o perfil só compila. Acrescente uma fase `test`.")
    if "ruff" in tools:
        phases.append({"name": "lint", "argv": [_PYTHON, "-m", "ruff", "check", "."]})
    if "mypy" in tools:
        phases.append({"name": "types", "argv": [_PYTHON, "-m", "mypy", "."]})
    extras = sorted(tools)
    if extras:
        notes.append(
            "A imagem padrão é o Python oficial, sem "
            + ", ".join(extras)
            + " nem as dependências do projeto. Troque `image` por uma imagem sua "
            "(com digest) que já contenha tudo o que as fases executam."
        )
    return phases


def _node_phases(manifest: str, root: Path, notes: list[str]) -> list[dict[str, Any]]:
    try:
        data = json.loads(manifest)
    except json.JSONDecodeError as error:
        raise ScaffoldError("package.json não é um JSON válido.") from error
    if not isinstance(data, dict):
        raise ScaffoldError("package.json deve ser um objeto.")
    phases: list[dict[str, Any]] = []
    main = data.get("main")
    if isinstance(main, str) and main and (root / main).is_file() and ".." not in Path(main).parts:
        phases.append({"name": "build", "argv": [_NODE, "--check", Path(main).as_posix()]})
    phases.append({"name": "test", "argv": [_NODE, "--test"]})
    dependencies = [key for key in ("dependencies", "devDependencies") if data.get(key)]
    if dependencies:
        notes.append(
            "O projeto declara dependências e o sandbox roda sem rede: troque `image` "
            "por uma imagem sua (com digest) que já contenha `node_modules`."
        )
    scripts = data.get("scripts")
    if isinstance(scripts, dict) and scripts.get("test"):
        notes.append(
            "O script `test` do package.json não é usado: fases só aceitam executáveis "
            "aprovados com argv explícito. Ajuste a fase `test` se `node --test` não servir."
        )
    return phases


def detect_ecosystem(root: Path) -> Ecosystem:
    python = (root / "pyproject.toml").is_file()
    node = (root / "package.json").is_file()
    if python and node:
        raise ScaffoldError(
            "pyproject.toml e package.json estão presentes; informe --ecosystem python|node."
        )
    if python:
        return "python"
    if node:
        return "node"
    raise ScaffoldError("nenhum pyproject.toml ou package.json encontrado neste diretório.")


def detect_provider(environ: Mapping[str, str]) -> str:
    for variable, backend in _PROVIDER_KEYS:
        if environ.get(variable, "").strip():
            return backend
    return "openrouter"


def _profile_name(root: Path, ecosystem: Ecosystem) -> str:
    slug = "".join(ch if ch.isalnum() else "-" for ch in root.resolve().name.lower()).strip("-")
    slug = "-".join(part for part in slug.split("-") if part)[:48].rstrip("-")
    if not slug or not slug[0].isalpha():
        return f"{ecosystem}-project"
    return slug if slug.endswith(f"-{ecosystem}") else f"{slug}-{ecosystem}"


def _toml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _config_toml(ecosystem: Ecosystem, provider: str, tools: set[str]) -> str:
    lines = [
        "# Gerado por `forgehand init`. Variáveis de ambiente vencem este arquivo.",
        "# A chave do provedor de LLM fica no ambiente, nunca aqui.",
        f"llm_provider_backend = {_toml_string(provider)}",
        'executor_workspace_root = "."',
        'repository_root = "."',
        "executor_apply_files_enabled = true",
    ]
    if ecosystem == "python":
        if "pytest" in tools:
            lines.append('pytest_validation_command = "python -m pytest -q"')
        if "ruff" in tools:
            lines.append('ruff_validation_command = "ruff check ."')
        if "mypy" in tools:
            lines.append('mypy_validation_command = "mypy ."')
    lines.append("agent_tools_allow_commands = true")
    return "\n".join(lines) + "\n"


def build_scaffold(
    root: Path,
    *,
    ecosystem: Ecosystem | None = None,
    environ: Mapping[str, str] | None = None,
) -> Scaffold:
    """Monta os dois rascunhos sem gravar nada."""
    if not root.is_dir():
        raise ScaffoldError("o caminho informado não é um diretório.")
    chosen = ecosystem or detect_ecosystem(root)
    notes: list[str] = []
    tools: set[str] = set()
    if chosen == "python":
        manifest = _read_manifest(root / "pyproject.toml")
        if manifest is None:
            raise ScaffoldError("pyproject.toml não encontrado.")
        tools = _python_tools(manifest, root)
        phases = _python_phases(tools, root, notes)
    else:
        manifest = _read_manifest(root / "package.json")
        if manifest is None:
            raise ScaffoldError("package.json não encontrado.")
        phases = _node_phases(manifest, root, notes)
    name = _profile_name(root, chosen)
    definition = {
        "ecosystem": chosen,
        "image": DEFAULT_IMAGES[chosen],
        "phases": phases,
        "auto_detect": True,
    }
    # O rascunho precisa passar pelo mesmo contrato que o servidor aplica.
    BuildProfile.model_validate({"name": name, **definition})
    return Scaffold(
        ecosystem=chosen,
        profile_name=name,
        config_toml=_config_toml(chosen, detect_provider(environ or {}), tools),
        profile_json=json.dumps({name: definition}, ensure_ascii=False, indent=2) + "\n",
        notes=notes,
    )


def write_scaffold(root: Path, scaffold: Scaffold, *, force: bool = False) -> list[Path]:
    """Grava os rascunhos; sem --force, nunca sobrescreve um arquivo existente."""
    targets = {
        root / CONFIG_FILENAME: scaffold.config_toml,
        root / PROFILE_FILENAME: scaffold.profile_json,
    }
    existing = [path.name for path in targets if path.exists() or path.is_symlink()]
    if existing and not force:
        raise ScaffoldError(
            f"{', '.join(existing)} já existe; use --force para sobrescrever."
        )
    for path, content in targets.items():
        if path.is_symlink():
            raise ScaffoldError(f"{path.name} é um link simbólico; remova-o antes.")
        path.write_text(content, encoding="utf-8")
    return list(targets)
