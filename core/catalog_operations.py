from __future__ import annotations

from typing import Any


def rename_category(
    tools: list[dict[str, Any]],
    categories: list[str],
    old_name: str,
    new_name: str,
) -> tuple[list[dict[str, Any]], list[str]]:
    updated_categories = [
        new_name if category == old_name else category
        for category in categories
    ]
    updated_tools = [
        {**tool, "category": new_name}
        if tool.get("category") == old_name
        else dict(tool)
        for tool in tools
    ]
    return updated_tools, updated_categories


def remove_category(
    tools: list[dict[str, Any]],
    categories: list[str],
    category_name: str,
    uncategorized_name: str,
) -> tuple[list[dict[str, Any]], list[str]]:
    updated_tools = [
        {**tool, "category": uncategorized_name}
        if tool.get("category") == category_name
        else dict(tool)
        for tool in tools
    ]
    updated_categories = [
        category for category in categories
        if category != category_name
    ]
    if uncategorized_name not in updated_categories:
        updated_categories.append(uncategorized_name)
    return updated_tools, updated_categories
