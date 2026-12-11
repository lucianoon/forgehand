"""As camadas são regra verificável, não convenção em docstring.

Os docstrings afirmavam uma direção de dependência que o código não
sustentava: agentes importavam resultados de `app.graph`, a infraestrutura
importava tipos e helpers de `app.agents`, e `app.providers` importava o
orçamento de chamadas de `app.infrastructure`. Todas apontavam para cima.
Os contratos compartilhados passaram a morar em `app.models`.

Este teste falha na próxima vez que isso acontecer.

Não é um mapa completo: `graph` e `infrastructure` são mutuamente acopladas
de propósito (o grafo usa tracing; a persistência serializa `WorkflowState`),
`api` é o composition root e enxerga tudo, e `factory` fica fora por ora. As
regras abaixo cobrem só as direções que precisam permanecer proibidas.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

APP_ROOT = Path(__file__).resolve().parents[2] / "app"

# camada -> pacotes de `app/` que ela NÃO pode importar
FORBIDDEN: dict[str, frozenset[str]] = {
    # Contratos compartilhados: folha absoluta.
    "models": frozenset(
        {"agents", "api", "factory", "graph", "infrastructure", "providers"}
    ),
    # Porta única para LLMs: não conhece quem a usa.
    "providers": frozenset({"agents", "api", "factory", "graph", "infrastructure"}),
    # Agentes falam com providers, models e infraestrutura; a orquestração é
    # que os injeta.
    "agents": frozenset({"api", "graph"}),
    # Infra não conhece agente nem composition root.
    "infrastructure": frozenset({"agents", "api"}),
    # O grafo recebe agentes por protocolo; não importa implementação.
    "graph": frozenset({"agents", "api"}),
}


def _imported_app_packages(module_path: Path) -> set[str]:
    """Pacotes de primeiro nível sob `app/` que este módulo importa."""
    tree = ast.parse(module_path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
        elif isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        for name in names:
            parts = name.split(".")
            if len(parts) > 1 and parts[0] == "app":
                imported.add(parts[1])
    return imported


def _modules_in(layer: str) -> list[Path]:
    return sorted((APP_ROOT / layer).rglob("*.py"))


@pytest.mark.parametrize("layer", sorted(FORBIDDEN))
def test_layer_does_not_depend_upward(layer: str):
    forbidden = FORBIDDEN[layer]
    violations: list[str] = []
    for module_path in _modules_in(layer):
        for package in sorted(_imported_app_packages(module_path) & forbidden):
            relative = module_path.relative_to(APP_ROOT.parent)
            violations.append(f"{relative} importa app.{package}")

    assert violations == [], (
        f"camada `{layer}` não pode importar {sorted(forbidden)}: "
        + "; ".join(violations)
    )


def test_layering_rules_cover_existing_layers():
    """Guarda contra a regra silenciosamente virar no-op se um pacote sumir."""
    for layer in FORBIDDEN:
        assert (APP_ROOT / layer).is_dir(), f"camada `{layer}` não existe mais"
        assert _modules_in(layer), f"camada `{layer}` está vazia"
