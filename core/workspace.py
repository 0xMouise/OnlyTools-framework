from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable


UsageProvider = Callable[[dict[str, Any]], tuple[int, float, bool]]


@dataclass(slots=True)
class WorkspaceSnapshot:
    sections: dict[str, list[dict[str, Any]]]
    metrics: dict[str, int]


def build_workspace(
    tools: list[dict[str, Any]],
    usage_provider: UsageProvider,
    health_status: dict[str, str] | None = None,
    limit: int = 16,
) -> WorkspaceSnapshot:
    health_status = health_status or {}
    rows = []
    for position, tool in enumerate(tools):
        count, last_used, favorite = usage_provider(tool)
        installed_at = _timestamp(tool.get("installed_at"))
        health = str(
            health_status.get(str(tool.get("name", "")), "ok")
        ).casefold()
        rows.append(
            {
                "tool": tool,
                "count": max(0, int(count)),
                "last_used": max(0.0, float(last_used)),
                "favorite": bool(favorite),
                "installed_at": installed_at,
                "unhealthy": health not in ("", "ok", "healthy", "unknown"),
                "position": position,
            }
        )

    favorites = [
        row["tool"]
        for row in rows
        if row["favorite"]
    ][:limit]
    recent = [
        row["tool"]
        for row in sorted(
            (item for item in rows if item["last_used"] > 0),
            key=lambda item: (item["last_used"], -item["position"]),
            reverse=True,
        )[:limit]
    ]
    installed = [
        row["tool"]
        for row in sorted(
            (item for item in rows if item["installed_at"] > 0),
            key=lambda item: (item["installed_at"], -item["position"]),
            reverse=True,
        )[:limit]
    ]
    recent_keys = {_tool_key(item) for item in recent}
    frequent = [
        row["tool"]
        for row in sorted(
            (
                item for item in rows
                if item["count"] > 0
                and _tool_key(item["tool"]) not in recent_keys
            ),
            key=lambda item: (
                item["count"],
                item["last_used"],
                -item["position"],
            ),
            reverse=True,
        )[:limit]
    ]
    unhealthy = [
        row["tool"]
        for row in rows
        if row["unhealthy"]
    ][:limit]

    smart = _unique_tools(
        [
            *favorites[:4],
            *recent[:6],
            *installed[:4],
            *frequent[:6],
            *unhealthy[:4],
        ],
        limit,
    )
    if not smart:
        smart = list(tools[:limit])

    return WorkspaceSnapshot(
        sections={
            "smart": smart,
            "recent": recent,
            "favorites": favorites,
            "installed": installed,
            "frequent": frequent,
            "unhealthy": unhealthy,
        },
        metrics={
            "total": len(tools),
            "recent": len(recent),
            "favorites": len(favorites),
            "installed": sum(bool(row["installed_at"]) for row in rows),
            "unhealthy": sum(bool(row["unhealthy"]) for row in rows),
        },
    )


def _unique_tools(
    tools: list[dict[str, Any]],
    limit: int,
) -> list[dict[str, Any]]:
    output = []
    seen = set()
    for tool in tools:
        key = _tool_key(tool)
        if key in seen:
            continue
        seen.add(key)
        output.append(tool)
        if len(output) >= limit:
            break
    return output


def _tool_key(tool: dict[str, Any]) -> str:
    return str(
        tool.get("_tool_id")
        or (
            f"{tool.get('name', '')}|{tool.get('category', '')}|"
            f"{tool.get('path', '')}"
        )
    ).casefold()


def _timestamp(value: Any) -> float:
    text = str(value or "").strip()
    if not text:
        return 0.0
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError):
        return 0.0
