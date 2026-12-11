"""Evidência de workspace acumulada entre rodadas de autocorreção."""

from __future__ import annotations

from typing import Any


def merge_workspace_evidence(
    previous: dict[str, Any] | None, current: Any
) -> dict[str, Any]:
    """Une o workspace de rodadas sucessivas de autocorreção.

    Arquivos aplicados/publicados/diffs acumulam por path (a rodada mais
    recente vence); remoções posteriores retiram o path dos publicados;
    o histórico de operações concatena. Checks (command_feedback),
    estratégia e demais chaves vêm sempre da rodada atual.
    """
    current_ws = dict(current) if isinstance(current, dict) else {}
    if not previous:
        return current_ws
    # Only artifact evidence carries over. Checks, errors and snapshots
    # must always describe this attempt, even when it has no operations.
    merged = dict(current_ws)

    def str_list(source: dict[str, Any], key: str) -> list[str]:
        value = source.get(key)
        return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []

    def path_items(source: dict[str, Any], key: str) -> list[dict[str, Any]]:
        value = source.get(key)
        return [
            v for v in value if isinstance(v, dict) and isinstance(v.get("path"), str)
        ] if isinstance(value, list) else []

    deleted_now = set(str_list(current_ws, "deleted_paths"))
    merged["applied_files"] = list(
        dict.fromkeys([*str_list(previous, "applied_files"), *str_list(current_ws, "applied_files")])
    )
    # Estado líquido por path em relação ao INÍCIO da tarefa: criado na
    # rodada 1 e editado na 2 continua 'created' (file_created vale);
    # criado e depois removido nunca existiu (sai de tudo, inclusive de
    # deleted_paths); removido e recriado é 'modified'.
    previous_diffs = {item["path"]: item for item in path_items(previous, "file_diffs")}
    created_before = {
        path for path, item in previous_diffs.items() if item.get("change_type") == "created"
    }
    vanished = created_before & deleted_now
    diffs = dict(previous_diffs)
    for path in deleted_now:
        diffs.pop(path, None)
    for item in path_items(current_ws, "file_diffs"):
        path = item["path"]
        net = dict(item)
        if "before_content" in previous_diffs.get(path, {}):
            net["before_content"] = previous_diffs[path]["before_content"]
        elif path in previous_diffs:
            if previous_diffs[path].get("change_type") == "created":
                net["before_content"] = None
            else:
                # An old checkpoint has no original bytes. The current
                # round's baseline must not masquerade as task-start data.
                net.pop("before_content", None)
        before = previous_diffs.get(path, {}).get("change_type")
        now = item.get("change_type")
        if before == "created" and now in {"modified", "unchanged"}:
            net["change_type"], net["changed"] = "created", True
        elif before == "deleted" and now == "created":
            net["change_type"], net["changed"] = "modified", True
        diffs[path] = net
    for path in vanished:
        diffs.pop(path, None)
    if diffs or "file_diffs" in previous or "file_diffs" in current_ws:
        merged["file_diffs"] = list(diffs.values())
    published = {item["path"]: item for item in path_items(previous, "published_files")}
    for path in deleted_now:
        published.pop(path, None)
    published.update({item["path"]: item for item in path_items(current_ws, "published_files")})
    if published or "published_files" in previous or "published_files" in current_ws:
        merged["published_files"] = list(published.values())
    republished = set(published) | vanished
    deleted = [
        p for p in dict.fromkeys([*str_list(previous, "deleted_paths"), *deleted_now])
        if p not in republished
    ]
    if deleted or "deleted_paths" in previous or "deleted_paths" in current_ws:
        merged["deleted_paths"] = deleted
    history = [
        *(previous.get("operation_history") or []),
        *(current_ws.get("operation_history") or []),
    ]
    if history:
        merged["operation_history"] = history
    return merged
