from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pypinyin import Style, lazy_pinyin
from core.catalog_repository import CatalogRepository
from core.tool_identity import portable_tool_path

from .user_data import UserData


@dataclass(slots=True)
class Tool:
    name: str
    tool_id: str = ""
    category: str = ""
    tool_type: str = ""
    description: str = ""
    path: str = ""
    params: str = ""
    url: str = ""
    tags: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict, repr=False)
    aliases: list[str] = field(default_factory=list)
    pinyin: str = ""
    pinyin_initials: str = ""

    @property
    def key(self) -> str:
        return self.tool_id or f"{self.name}|{self.category}|{self.path}"

    @property
    def initials(self) -> str:
        parts = re.findall(r"[A-Za-z0-9]+", self.name)
        return "".join(part[0] for part in parts).lower()

    @property
    def haystack(self) -> str:
        return " ".join(
            [
                self.name,
                self.category,
                self.tool_type,
                self.description,
                " ".join(self.tags),
                " ".join(self.aliases),
                self.pinyin,
                self.pinyin_initials,
                self.path,
            ]
        ).lower()


class Catalog:
    def __init__(self, onefox_root: Path, user_data: UserData):
        self.root = onefox_root
        self.user_data = user_data
        self.tools: list[Tool] = []

    def load(self) -> list[Tool]:
        snapshot = CatalogRepository(self.root).load()
        records = snapshot.tools

        tools: list[Tool] = []
        for item in records:
            if not isinstance(item, dict) or not (item.get("name") or item.get("tool_name")):
                continue
            name = str(item.get("name") or item.get("tool_name") or "").strip()
            aliases = self.user_data.aliases_for(name)
            searchable = " ".join(
                [
                    name,
                    str(item.get("category") or ""),
                    str(item.get("description") or ""),
                    " ".join(str(tag) for tag in item.get("tags", []) if tag),
                    " ".join(aliases),
                ]
            )
            tools.append(
                Tool(
                name=name,
                tool_id=str(item.get("_tool_id") or ""),
                category=str(item.get("category") or item.get("tool_category") or "").strip(),
                tool_type=str(item.get("type") or "").strip(),
                description=str(item.get("description") or "").strip(),
                path=str(item.get("path") or "").strip(),
                params=str(item.get("params") or "").strip(),
                url=str(item.get("url") or "").strip(),
                tags=[str(tag) for tag in item.get("tags", []) if tag],
                raw=item,
                aliases=aliases,
                pinyin=(
                    " ".join(lazy_pinyin(searchable))
                    + " "
                    + "".join(lazy_pinyin(searchable))
                ).lower(),
                pinyin_initials=re.sub(
                    r"[^a-z0-9]",
                    "",
                    "".join(lazy_pinyin(searchable, style=Style.FIRST_LETTER)).lower(),
                ),
            )
            )
        key_mapping: dict[str, str] = {}
        for tool in tools:
            if not tool.tool_id:
                continue
            item = tool.raw
            raw_path = str(item.get("path") or "").strip()
            portable_path = portable_tool_path(raw_path, self.root)
            legacy_paths = {
                raw_path,
                "/" + portable_path.lstrip("/"),
                portable_path,
            }
            for legacy_path in legacy_paths:
                key_mapping[
                    f"{tool.name}|{tool.category}|{legacy_path}"
                ] = tool.tool_id
        self.user_data.migrate_tool_keys(key_mapping)
        self.tools = tools
        return self.tools

    def search(self, query: str, limit: int = 12) -> list[Tool]:
        query = " ".join(query.lower().split())
        if not query:
            return self.tools[:limit]

        tokens = query.split()
        ranked: list[tuple[int, int, int, Tool]] = []
        for position, tool in enumerate(self.tools):
            strength = _match_strength(tool, tokens)
            if strength == 0:
                continue
            count, last_used = self.user_data.usage_for(tool.key)
            score = _score(
                tool,
                query,
                tokens,
                count,
                last_used,
                self.user_data.is_favorite(tool.key),
            )
            ranked.append((strength, score, -position, tool))

        if not ranked:
            return []
        strongest = max(row[0] for row in ranked)
        ranked = [row for row in ranked if row[0] == strongest]
        ranked.sort(key=lambda row: (row[1], row[2]), reverse=True)
        return [row[3] for row in ranked[:limit]]

    def recent(self, limit: int = 12) -> list[Tool]:
        ranked = sorted(
            self.tools,
            key=lambda tool: self.user_data.usage_for(tool.key)[1],
            reverse=True,
        )
        return [tool for tool in ranked if self.user_data.usage_for(tool.key)[1] > 0][:limit]

    def favorites(self, limit: int = 12) -> list[Tool]:
        favorites = [tool for tool in self.tools if self.user_data.is_favorite(tool.key)]
        favorites.sort(
            key=lambda tool: (
                self.user_data.usage_for(tool.key)[1],
                self.user_data.usage_for(tool.key)[0],
            ),
            reverse=True,
        )
        return favorites[:limit]

    def by_key(self, key: str) -> Tool | None:
        return next((tool for tool in self.tools if tool.key == key), None)


def _is_subsequence(needle: str, haystack: str) -> bool:
    iterator = iter(haystack)
    return all(character in iterator for character in needle)


def _match_strength(tool: Tool, tokens: list[str]) -> int:
    name = tool.name.lower()
    aliases = [alias.lower() for alias in tool.aliases]
    tags = [tag.lower() for tag in tool.tags]
    metadata = " ".join(
        [tool.category, tool.description, tool.tool_type, tool.path]
    ).lower()
    strengths: list[int] = []
    for token in tokens:
        if token in name:
            strengths.append(4)
        elif (
            any(token in alias for alias in aliases)
            or any(token in tag for tag in tags)
            or token in tool.pinyin
            or token in tool.pinyin_initials
            or token == tool.initials
        ):
            strengths.append(3)
        elif token in metadata:
            strengths.append(2)
        elif _is_subsequence(token, tool.haystack):
            strengths.append(1)
        else:
            return 0
    return min(strengths)


def _score(
    tool: Tool,
    query: str,
    tokens: list[str],
    launch_count: int,
    last_used: float,
    favorite: bool,
) -> int:
    name = tool.name.lower()
    score = 0
    if name == query:
        score += 1000
    if name.startswith(query):
        score += 600
    if query in name:
        score += 400
    if query == tool.initials:
        score += 350
    if query == tool.pinyin_initials:
        score += 450
    if tool.pinyin_initials.startswith(query):
        score += 220
    if query in tool.pinyin:
        score += 180
    if any(query == alias.lower() for alias in tool.aliases):
        score += 500
    if any(query in alias.lower() for alias in tool.aliases):
        score += 240
    score += sum(120 for token in tokens if name.startswith(token))
    score += sum(80 for token in tokens if token in name)
    score += sum(30 for token in tokens if token in tool.category.lower())
    score += min(launch_count, 25) * 5
    if last_used:
        import time

        age_hours = max(0.0, (time.time() - last_used) / 3600)
        score += max(0, int(120 - min(age_hours, 120)))
    if favorite:
        score += 180
    score += max(0, 40 - len(name))
    return score
