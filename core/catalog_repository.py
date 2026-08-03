from __future__ import annotations

from contextlib import AbstractContextManager
import ctypes
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
from typing import Any

from .tool_identity import ToolIdentityStore


META_SCHEMA_VERSION = 1
WAIT_OBJECT_0 = 0
WAIT_ABANDONED = 0x80
WAIT_TIMEOUT = 0x102


class StaleCatalogError(RuntimeError):
    pass


class CatalogLockError(RuntimeError):
    pass


@dataclass(slots=True)
class CatalogSnapshot:
    tools: list[dict[str, Any]]
    categories: list[str]
    revision: int
    content_hash: str


class CatalogMutex(AbstractContextManager):
    _fallback_locks: dict[str, threading.Lock] = {}
    _fallback_guard = threading.Lock()

    def __init__(self, root: Path, timeout_ms: int = 5000):
        root_hash = hashlib.sha256(
            str(root.resolve()).casefold().encode("utf-8")
        ).hexdigest()[:24]
        self.name = f"Local\\OnlyTools.Catalog.{root_hash}"
        self.timeout_ms = timeout_ms
        self.handle = None
        self.fallback = None

    def __enter__(self):
        if os.name != "nt":
            with self._fallback_guard:
                self.fallback = self._fallback_locks.setdefault(
                    self.name,
                    threading.Lock(),
                )
            if not self.fallback.acquire(timeout=self.timeout_ms / 1000):
                raise CatalogLockError("等待工具配置写锁超时")
            return self

        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_bool,
            ctypes.c_wchar_p,
        ]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.WaitForSingleObject.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
        ]
        kernel32.WaitForSingleObject.restype = ctypes.c_uint32
        self.handle = kernel32.CreateMutexW(None, False, self.name)
        if not self.handle:
            raise CatalogLockError("无法创建工具配置写锁")
        result = kernel32.WaitForSingleObject(
            self.handle,
            self.timeout_ms,
        )
        if result not in (WAIT_OBJECT_0, WAIT_ABANDONED):
            kernel32.CloseHandle(self.handle)
            self.handle = None
            if result == WAIT_TIMEOUT:
                raise CatalogLockError("等待工具配置写锁超时")
            raise CatalogLockError(f"获取工具配置写锁失败：{result}")
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        if self.fallback is not None:
            self.fallback.release()
            self.fallback = None
        if self.handle is not None:
            kernel32 = ctypes.windll.kernel32
            kernel32.ReleaseMutex(self.handle)
            kernel32.CloseHandle(self.handle)
            self.handle = None
        return False


class CatalogRepository:
    def __init__(
        self,
        root: Path | str,
        default_categories: list[str] | None = None,
    ):
        self.root = Path(root).resolve()
        self.config_dir = self.root / "config"
        self.tools_path = self.config_dir / "tools.json"
        self.categories_path = self.config_dir / "categories.json"
        self.meta_path = self.config_dir / "catalog.meta.json"
        self.default_categories = list(default_categories or [])
        self.identities = ToolIdentityStore(self.root)

    def load(self, sync_identities: bool = True) -> CatalogSnapshot:
        tools = self._load_tools()
        categories = self._load_categories()
        if sync_identities:
            self.identities.sync(tools)
        portable = self._serialize_tools(tools)
        content_hash = self._content_hash(portable, categories)
        metadata = self._load_metadata()
        revision = (
            int(metadata.get("revision", 0))
            if metadata.get("content_hash") == content_hash
            else 0
        )
        return CatalogSnapshot(
            tools=tools,
            categories=categories,
            revision=revision,
            content_hash=content_hash,
        )

    def save(
        self,
        tools: list[dict[str, Any]],
        categories: list[str],
        expected: CatalogSnapshot | None = None,
    ) -> CatalogSnapshot:
        with CatalogMutex(self.root):
            current = self.load(sync_identities=False)
            if expected is not None and (
                expected.revision != current.revision
                or expected.content_hash != current.content_hash
            ):
                raise StaleCatalogError(
                    "工具配置已被其他窗口修改，请重新加载后再保存"
                )

            portable = self._serialize_tools(tools)
            clean_categories = self._unique_categories(categories)
            new_hash = self._content_hash(portable, clean_categories)
            metadata = {
                "schema_version": META_SCHEMA_VERSION,
                "revision": current.revision + 1,
                "content_hash": new_hash,
            }
            self._atomic_write_bundle(
                [
                    (self.tools_path, portable),
                    (
                        self.categories_path,
                        {"categories": clean_categories},
                    ),
                    (self.meta_path, metadata),
                ]
            )
            snapshot = self.load(sync_identities=True)
            snapshot.revision = metadata["revision"]
            snapshot.content_hash = new_hash
            return snapshot

    def _load_tools(self) -> list[dict[str, Any]]:
        try:
            payload = json.loads(
                self.tools_path.read_text(encoding="utf-8-sig")
            )
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as exc:
            raise ValueError(f"无法读取 tools.json：{exc}") from exc
        if isinstance(payload, dict):
            records = (
                payload.get("tools")
                or payload.get("data")
                or payload.get("items")
                or []
            )
        else:
            records = payload
        if not isinstance(records, list):
            raise ValueError("tools.json 的工具列表必须是数组")
        return [
            normalized
            for item in records
            if (normalized := self._normalize_tool(item)) is not None
        ]

    def _normalize_tool(
        self,
        item: Any,
    ) -> dict[str, Any] | None:
        if not isinstance(item, dict):
            return None
        tool = dict(item)
        aliases = {
            "tool_name": "name",
            "title": "name",
            "tool_title": "name",
            "tool_category": "category",
            "cate": "category",
            "tool_type": "type",
            "env": "type",
            "env_type": "type",
            "tool_path": "path",
            "file": "path",
            "filepath": "path",
            "tool_params": "params",
            "param": "params",
            "args": "params",
            "tool_url": "url",
            "link": "url",
            "tool_desc": "description",
            "desc": "description",
            "priority": "weight",
            "order": "weight",
            "tag": "tags",
        }
        for old_key, new_key in aliases.items():
            if new_key not in tool and old_key in tool:
                tool[new_key] = tool.get(old_key)
        for field in (
            "name",
            "category",
            "type",
            "path",
            "params",
            "url",
            "description",
            "group",
        ):
            tool.setdefault(field, "")
        try:
            tool["weight"] = int(tool.get("weight", 0) or 0)
        except (TypeError, ValueError):
            tool["weight"] = 0
        tags = tool.get("tags", [])
        if isinstance(tags, str):
            tags = [tag.strip() for tag in tags.split(",") if tag.strip()]
        tool["tags"] = tags if isinstance(tags, list) else []

        raw_path = str(tool.get("path", "") or "")
        normalized_path = raw_path.replace("\\", "/").strip()
        if normalized_path.casefold().startswith("/tools/"):
            tool["path"] = str(
                self.root / normalized_path.lstrip("/")
            )
        return tool

    def _load_categories(self) -> list[str]:
        try:
            payload = json.loads(
                self.categories_path.read_text(encoding="utf-8-sig")
            )
        except FileNotFoundError:
            return list(self.default_categories)
        except (OSError, ValueError) as exc:
            raise ValueError(f"无法读取 categories.json：{exc}") from exc
        categories = (
            payload.get("categories")
            if isinstance(payload, dict)
            else payload
        )
        if not isinstance(categories, list):
            raise ValueError("categories.json 的 categories 必须是数组")
        return self._unique_categories(categories)

    def _serialize_tools(
        self,
        tools: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        tools_root = self.root / "tools"
        output = []
        for item in tools:
            tool = {
                key: value
                for key, value in item.items()
                if not str(key).startswith("_")
            }
            raw_path = str(tool.get("path", "") or "")
            if raw_path:
                candidate = Path(raw_path)
                if not candidate.is_absolute():
                    candidate = tools_root / candidate
                try:
                    relative = candidate.absolute().relative_to(
                        tools_root.absolute()
                    )
                    tool["path"] = "/" + str(
                        Path("tools") / relative
                    ).replace("\\", "/")
                except ValueError:
                    tool["path"] = str(candidate.absolute())
            tool.setdefault("tags", [])
            tool.setdefault("group", "")
            output.append(tool)
        return output

    def _load_metadata(self) -> dict[str, Any]:
        try:
            payload = json.loads(
                self.meta_path.read_text(encoding="utf-8-sig")
            )
            return payload if isinstance(payload, dict) else {}
        except (FileNotFoundError, OSError, ValueError):
            return {}

    @staticmethod
    def _unique_categories(categories: list[Any]) -> list[str]:
        output = []
        seen = set()
        for category in categories:
            text = str(category).strip()
            folded = text.casefold()
            if text and folded not in seen:
                seen.add(folded)
                output.append(text)
        return output

    @staticmethod
    def _content_hash(
        tools: list[dict[str, Any]],
        categories: list[str],
    ) -> str:
        payload = json.dumps(
            {"tools": tools, "categories": categories},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    def _atomic_write_bundle(
        items: list[tuple[Path, Any]],
    ) -> None:
        staged: list[tuple[Path, Path]] = []
        originals: dict[Path, bytes | None] = {}
        try:
            for path, payload in items:
                path.parent.mkdir(parents=True, exist_ok=True)
                originals[path] = (
                    path.read_bytes() if path.exists() else None
                )
                descriptor, temporary = tempfile.mkstemp(
                    suffix=".tmp",
                    prefix=".catalog_",
                    dir=path.parent,
                )
                temporary_path = Path(temporary)
                with os.fdopen(
                    descriptor,
                    "w",
                    encoding="utf-8",
                ) as handle:
                    json.dump(
                        payload,
                        handle,
                        ensure_ascii=False,
                        indent=2,
                    )
                    handle.flush()
                    os.fsync(handle.fileno())
                staged.append((temporary_path, path))

            for path, _ in items:
                if path.exists():
                    shutil.copy2(path, path.with_name(path.name + ".bak"))
            for temporary_path, path in staged:
                os.replace(temporary_path, path)
        except Exception:
            for temporary_path, _ in staged:
                temporary_path.unlink(missing_ok=True)
            for path, content in originals.items():
                if content is None:
                    path.unlink(missing_ok=True)
                    continue
                descriptor, temporary = tempfile.mkstemp(
                    suffix=".restore",
                    prefix=".catalog_",
                    dir=path.parent,
                )
                temporary_path = Path(temporary)
                with os.fdopen(descriptor, "wb") as handle:
                    handle.write(content)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary_path, path)
            raise
