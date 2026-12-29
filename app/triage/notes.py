"""O que mudou entre duas versões e onde o repositório usa a biblioteca.

Só leitura e sem LLM: os trechos são copiados das notas originais. Quando não há
nota, ou ela não diz nada, o resultado declara isso. Nada aqui muda o veredito.
"""

from __future__ import annotations

import ast
import io
import json
import re
import tarfile
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath
from typing import Any

from app.triage.rules import Update, version_numbers

_MAX_EXCERPTS = 8
_MAX_FILES = 5
_MAX_TEXT = 260
_MAX_FILE_BYTES = 1_000_000
_MAX_TREE_BYTES = 500_000_000

_HEADING = re.compile(r"^(#{1,6})\s+(.+)$|^\*\*([^*]+)\*\*:?\s*$")
_BREAKING_TITLE = re.compile(r"(?i)breaking|\bremov(?:ed|als?)\b|deprecat|incompatib")
_BREAKING_LINE = re.compile(
    r"(?i)\bbreaking[- ]change|\[breaking\]|\bbreaking:|💥"
    r"|\b(?:drop(?:s|ped)?|remov(?:e|es|ed)) (?:\w+ )?support\b"
    r"|\bdrop(?:s|ped)? python\b"
    r"|\bminimum (?:\w+ ){0,3}version|\b(?:now )?requires? python\b"
    r"|\b(?:has|have|is|are) (?:now |been |now been )?(?:removed|deprecated)\b"
    r"|\bbackwards?[- ]incompatib|^\W*\w+(?:\([^)]*\))?!:"
)
_NOT_BREAKING = re.compile(r"(?i)\b(?:no|not|non|without)[ -](?:an? |any )?breaking")
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_URL = re.compile(r"https://[^\s)>\"'\]]+")
_TAG = re.compile(r"^(?:(?P<name>.*?)(?:==|[@/_-]))?v?(?P<version>\d+(?:\.\d+)*)$")

# Pacotes comuns cujo nome de import é diferente do nome instalado.
_IMPORTS = {
    "beautifulsoup4": "bs4",
    "opencv-python": "cv2",
    "opencv-python-headless": "cv2",
    "pillow": "PIL",
    "pyjwt": "jwt",
    "python-dateutil": "dateutil",
    "python-dotenv": "dotenv",
    "python-multipart": "multipart",
    "pyyaml": "yaml",
    "scikit-learn": "sklearn",
}
_JAVASCRIPT = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts"}
_COMMAND_FILES = {
    ".pre-commit-config.yaml",
    "Dockerfile",
    "Makefile",
    "justfile",
    "noxfile.py",
    "tox.ini",
}


@dataclass(frozen=True)
class Excerpt:
    version: str
    text: str
    url: str


@dataclass(frozen=True)
class Change:
    name: str
    old: str
    new: str
    summary: str
    notes_url: str = ""
    excerpts: list[Excerpt] = field(default_factory=list)
    used_in: list[str] = field(default_factory=list)
    usage: str = ""


# --- notas de versão -------------------------------------------------------


def _tag(tag: str) -> tuple[str, tuple[int, ...]] | None:
    match = _TAG.match(tag)
    if not match:
        return None
    version = tuple(int(part) for part in match["version"].split("."))
    return _normalized(match["name"] or ""), version


def _normalized(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def releases_for(
    update: Update, source: str, releases: Iterable[dict[str, Any]]
) -> dict[tuple[int, ...], dict[str, Any]]:
    """Notas publicadas deste pacote, por versão.

    Um repositório pode publicar vários pacotes. Se há tags com o nome deste,
    valem só elas; depois as sem nome; por fim as com o nome do repositório."""
    groups: dict[int, dict[tuple[int, ...], dict[str, Any]]] = {0: {}, 1: {}, 2: {}}
    owner, repo = (_normalized(part) for part in source.split("/"))
    ranks = {repo: 2, f"{owner}-{repo}": 2, "": 1, _normalized(update.name): 0}
    for release in releases:
        parsed = _tag(str(release["tag_name"]))
        if release.get("draft") or release.get("prerelease") or not parsed:
            continue
        rank = ranks.get(parsed[0])
        if rank is not None:
            groups[rank].setdefault(parsed[1], release)
    return groups[0] or groups[1] or groups[2]


def _after(version: tuple[int, ...], limit: list[int]) -> bool:
    """`version` é posterior a `limit`? "7" sozinho significa a série 7 inteira."""
    if len(limit) == 1:
        return version[0] > limit[0]
    size = max(len(version), len(limit))
    return _padded(version, size) > _padded(limit, size)


def _padded(version: Iterable[int], size: int) -> list[int]:
    numbers = list(version)
    return numbers + [0] * (size - len(numbers))


def reaches(update: Update, versions: Iterable[tuple[int, ...]]) -> bool:
    """As notas lidas chegam até a versão atual ou antes dela?"""
    old = version_numbers(update.old)
    return any(not _after(version, old) for version in versions)


def describe(
    update: Update, source: str, releases: list[dict[str, Any]], *, complete: bool
) -> Change:
    old, new = version_numbers(update.old), version_numbers(update.new)
    page = f"https://github.com/{source}/releases"
    base = Change(update.name, update.old, update.new, "")
    if not old or not new:
        return replace(base, summary="versão desconhecida; não sei quais notas ler")
    known = releases_for(update, source, releases)
    wanted = sorted(
        (v for v in known if _after(v, old) and not _after(v, new)), reverse=True
    )
    if not wanted:
        return replace(
            base,
            summary="não encontrei notas destas versões no GitHub",
            notes_url=f"https://github.com/{source}",
        )
    excerpts: list[Excerpt] = []
    empty = 0
    pointer = ""
    for version in wanted:
        body = str(known[version].get("body") or "")
        if not _says_something(body):
            empty += 1
            found = _URL.search(body)
            pointer = pointer or (found.group(0).rstrip(".,") if found else "")
        name = ".".join(map(str, version))
        url = str(known[version].get("html_url") or page)
        excerpts += [Excerpt(name, text, url) for text in breaking_lines(body)]
    shown = _spread(excerpts)
    total = len(wanted)
    parts = [f"li {total} nota(s)"]
    if empty == total:
        parts.append("elas não dizem o que mudou" + (f"; veja {pointer}" if pointer else ""))
    elif excerpts:
        parts.append(f"{len(excerpts)} trecho(s) indicam possível quebra")
        hidden = dict.fromkeys(e.version for e in excerpts if e not in shown)
        if hidden:
            parts.append(f"mostro {len(shown)}, há mais em {', '.join(hidden)}")
    else:
        parts.append("não achei menção a quebra, remoção ou versão mínima; confira")
    if 0 < empty < total:
        parts.append(f"{empty} não dizem o que mudou")
    if _after(tuple(new), list(wanted[0])) and len(new) > 1:
        parts.append(f"falta a nota da {update.new}")
    if not complete:
        parts.append("há notas mais antigas que não li")
    return replace(base, summary="; ".join(parts), notes_url=page, excerpts=shown)


def _spread(excerpts: list[Excerpt]) -> list[Excerpt]:
    """Limita a lista sem deixar uma versão só ocupar todo o espaço."""
    seen: dict[str, int] = {}
    ranked = []
    for index, item in enumerate(excerpts):
        ranked.append((seen.get(item.version, 0), index, item))
        seen[item.version] = seen.get(item.version, 0) + 1
    chosen = sorted(ranked, key=lambda entry: entry[:2])[:_MAX_EXCERPTS]
    return [item for _, _, item in sorted(chosen, key=lambda entry: entry[1])]


def _says_something(body: str) -> bool:
    """Falso para nota vazia ou que só aponta para outra página."""
    words = len(re.findall(r"\w{3,}", _URL.sub("", _LINK.sub(r"\1", body))))
    elsewhere = any("//github.com/" not in url for url in _URL.findall(body))
    return words >= (8 if elsewhere else 1)


def breaking_lines(body: str) -> list[str]:
    """Trechos originais em seções de quebra ou com frases inequívocas."""
    found: dict[str, None] = {}
    level = 0  # nível do título de quebra em que estamos; 0 = fora
    fenced = False
    section: list[str] = []

    def close() -> None:
        bullets = [line for line in section if re.match(r"[-*+] ", line)]
        for line in bullets or section:
            found.setdefault(_clean(line))
        section.clear()

    for raw in re.sub(r"(?s)<!--.*?-->", "", body).splitlines():
        line = raw.rstrip()
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if fenced or not line.strip():
            continue
        heading = _HEADING.match(line)
        if heading:
            depth = len(heading[1]) if heading[1] else 7
            if level and depth <= level:
                close()
                level = 0
            title = heading[2] or heading[3]
            if (
                not level
                and _BREAKING_TITLE.search(title)
                and not _NOT_BREAKING.search(title)
            ):
                level = depth
        elif level:
            if line == line.lstrip():
                section.append(line)
        elif _BREAKING_LINE.search(line) and not _NOT_BREAKING.search(line):
            found.setdefault(_clean(line))
    close()
    # Frases inequívocas primeiro: são as que sobrevivem ao limite de trechos.
    lines = [text for text in found if len(text) > 3]
    return sorted(lines, key=lambda text: not _BREAKING_LINE.search(text))


def _clean(line: str) -> str:
    text = _LINK.sub(r"\1", line)
    # Tira a formatação, mas nunca dentro de `código`: `**extra` precisa ficar igual.
    text = re.sub(
        r"(`[^`]*`)|<[^>]+>|\*\*|\\(?=[\[\]_*])", lambda m: m[1] or "", text
    )
    text = re.sub(r"^\s*[-*+]\s+", "", text)
    text = re.sub(r"\s*(?:\(#\d+\)|(?:PR #\d+ )?(?:by|in) (?:@\S+|https://\S+))", "", text)
    text = " ".join(text.split())
    return text if len(text) <= _MAX_TEXT else text[: _MAX_TEXT - 1].rstrip() + "…"


# --- onde o repositório usa ------------------------------------------------


def read_sources(archive: bytes) -> dict[str, str]:
    """Lê do .tar.gz, em memória, os arquivos em que faz sentido procurar."""
    files: dict[str, str] = {}
    total = 0
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r|gz") as tar:
        for member in tar:
            total += member.size
            if total > _MAX_TREE_BYTES:
                raise ValueError("repositório grande demais")
            path = member.name.partition("/")[2]
            if not member.isfile() or member.size > _MAX_FILE_BYTES:
                continue
            if _searchable(path) and (handle := tar.extractfile(member)):
                files[path] = handle.read().decode("utf-8", "replace")
    return files


def _searchable(path: str) -> bool:
    pure = PurePosixPath(path)
    if {"node_modules", ".venv", "vendor", "dist"} & set(pure.parts):
        return False
    return (
        pure.suffix in _JAVASCRIPT | {".py", ".ipynb", ".sh"}
        or pure.name in _COMMAND_FILES
        or _is_action(path)
    )


def _is_action(path: str) -> bool:
    return path.endswith((".yml", ".yaml")) and (
        path.startswith(".github/") or PurePosixPath(path).stem == "action"
    )


def find_usage(
    name: str, ecosystem: str, files: dict[str, str]
) -> tuple[list[str], str]:
    """Devolve (arquivo:linha, resumo). O ecossistema vem do branch do Dependabot."""
    if ecosystem == "github_actions":
        pattern = re.compile(rf"\buses:\s*['\"]?{re.escape(name)}(?:/[^@\s]+)?@", re.I)
        hits = _grep(pattern, {p: t for p, t in files.items() if _is_action(p)})
        return _listed(hits, "usado em", "não encontrei workflow que use")
    if ecosystem in {"pip", "uv"}:
        module = _IMPORTS.get(_normalized(name), name.replace("-", "_"))
        hits = {
            path: line
            for path, text in files.items()
            if (line := _python_import(path, text, module))
        }
    elif ecosystem in {"npm_and_yarn", "bun"}:
        quoted = rf"['\"]{re.escape(name)}(?:/[^'\"]*)?['\"]"
        pattern = re.compile(rf"(?:\bfrom|\bimport|\brequire\(|\bimport\()\s*{quoted}")
        hits = _grep(
            pattern,
            {p: t for p, t in files.items() if PurePosixPath(p).suffix in _JAVASCRIPT},
        )
    else:
        return [], "não sei procurar usos neste tipo de dependência"
    if hits:
        return _listed(hits, "importado em", "")
    command = re.compile(rf"(?<![\w./-]){re.escape(name)}(?![\w-])", re.I)
    cited = _grep(
        command,
        {
            p: t
            for p, t in files.items()
            if _is_action(p) or p.endswith(".sh") or PurePosixPath(p).name in _COMMAND_FILES
        },
    )
    return _listed(
        cited,
        "sem import direto; citado em",
        "não encontrei import; pode ser usada só por outra biblioteca",
    )


def _grep(pattern: re.Pattern[str], files: dict[str, str]) -> dict[str, int]:
    hits = {}
    for path, text in files.items():
        for number, line in enumerate(text.splitlines(), 1):
            if not line.lstrip().startswith(("#", "//")) and pattern.search(line):
                hits[path] = number
                break
    return hits


def _python_import(path: str, text: str, module: str) -> int:
    """Linha do primeiro import do módulo; 0 se não houver."""
    if path.endswith(".ipynb"):
        return 1 if _notebook_imports(text, module) else 0
    if not path.endswith(".py") or module not in text:
        return 0
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return 0
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and not node.level:
            names = [node.module or ""]
        else:
            continue
        if any(name.split(".")[0] == module for name in names):
            lines.append(node.lineno)
    return min(lines, default=0)


def _notebook_imports(text: str, module: str) -> bool:
    try:
        cells = json.loads(text)["cells"]
        code = "\n".join(
            "".join(cell["source"]) for cell in cells if cell["cell_type"] == "code"
        )
    except (ValueError, KeyError, TypeError):
        return False
    name = re.escape(module)
    return bool(re.search(rf"(?m)^\s*(?:from|import)\s+{name}(?=[\s.,]|$)", code))


def _listed(hits: dict[str, int], label: str, missing: str) -> tuple[list[str], str]:
    if not hits:
        return [], missing
    # Código do produto primeiro; testes depois.
    paths = sorted(hits, key=lambda p: ("test" in p.lower(), p))
    return [f"{p}:{hits[p]}" for p in paths[:_MAX_FILES]], f"{label} {len(hits)} arquivo(s)"
