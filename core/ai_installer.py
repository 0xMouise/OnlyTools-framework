from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import tarfile
import tempfile
from typing import Callable, Iterable
from urllib.parse import unquote, urlparse
from urllib.request import Request, urlopen
import zipfile

from .catalog_repository import CatalogRepository


class InstallError(RuntimeError):
    """A user-facing, recoverable installation error."""


class SourceKind(str, Enum):
    GITHUB = "github"
    ARCHIVE_URL = "archive_url"
    LOCAL_ARCHIVE = "local_archive"


@dataclass(slots=True)
class InstallSource:
    original: str
    kind: SourceKind
    url: str = ""
    local_path: Path | None = None
    github_owner: str = ""
    github_repo: str = ""


@dataclass(slots=True)
class EntryCandidate:
    relative_path: str
    tool_type: str
    score: int
    reasons: list[str] = field(default_factory=list)


@dataclass(slots=True)
class InstallPlan:
    source: InstallSource
    name: str
    category: str
    destination_name: str
    warnings: list[str] = field(default_factory=list)
    resolved_url: str = ""
    archive_path: Path | None = None
    staging_dir: Path | None = None
    payload_root: Path | None = None
    sha256: str = ""
    download_size: int = 0
    extracted_size: int = 0
    extracted_files: int = 0
    candidates: list[EntryCandidate] = field(default_factory=list)
    recommended_category: str = "其他工具"


ProgressCallback = Callable[[str], None]


class AIInstallEngine:
    ARCHIVE_SUFFIXES = (".zip", ".tar.gz", ".tgz")
    MAX_DOWNLOAD_BYTES = 1024 * 1024 * 1024
    MAX_EXTRACTED_BYTES = 2 * 1024 * 1024 * 1024
    MAX_ARCHIVE_FILES = 20_000
    MAX_COMPRESSION_RATIO = 1_000
    URL_RE = re.compile(r"https?://[^\s'\"<>]+", re.IGNORECASE)
    GITHUB_RE = re.compile(
        r"^https://github\.com/([^/\s]+)/([^/\s?#]+)",
        re.IGNORECASE,
    )

    def __init__(
        self,
        root: Path | str,
        repository: CatalogRepository | None = None,
    ):
        self.root = Path(root).resolve()
        self.tools_root = self.root / "tools"
        self.staging_root = self.root / "config" / "install_staging"
        self.repository = repository or CatalogRepository(self.root)

    def parse_source(self, text: str) -> InstallSource:
        original = str(text or "").strip()
        if not original:
            raise InstallError("请先粘贴 GitHub 地址、压缩包链接或下载命令。")

        local_text = original.strip().strip("\"'")
        local_path = Path(local_text)
        try:
            is_local_file = local_path.is_file()
        except OSError:
            is_local_file = False
        if is_local_file:
            self._ensure_archive_name(local_path.name)
            return InstallSource(
                original=original,
                kind=SourceKind.LOCAL_ARCHIVE,
                local_path=local_path.resolve(),
            )

        urls = [self._clean_url(value) for value in self.URL_RE.findall(original)]
        https_urls = [value for value in urls if value.lower().startswith("https://")]
        if not https_urls:
            if urls:
                raise InstallError("只允许 HTTPS 下载来源，已拒绝不安全的 HTTP 地址。")
            raise InstallError(
                "没有识别到可下载地址。命令模式只提取 HTTPS URL，不会执行脚本。"
            )

        url = https_urls[-1]
        github = self.GITHUB_RE.match(url)
        if github:
            owner = github.group(1)
            repo = github.group(2)
            if repo.lower().endswith(".git"):
                repo = repo[:-4]
            return InstallSource(
                original=original,
                kind=SourceKind.GITHUB,
                url=url,
                github_owner=owner,
                github_repo=repo,
            )

        self._ensure_archive_name(urlparse(url).path)
        return InstallSource(
            original=original,
            kind=SourceKind.ARCHIVE_URL,
            url=url,
        )

    def create_plan(
        self,
        text: str,
        category: str = "其他工具",
    ) -> InstallPlan:
        source = self.parse_source(text)
        if source.kind == SourceKind.GITHUB:
            raw_name = source.github_repo
        elif source.local_path is not None:
            raw_name = self._archive_stem(source.local_path.name)
        else:
            raw_name = self._archive_stem(Path(urlparse(source.url).path).name)
        name = self._display_name(raw_name)
        destination_name = self._safe_component(name)
        recommended_category = self.infer_category(name, source.original)
        warnings = [
            "安装包属于第三方内容；OnlyTools 不会自动运行安装后的程序。",
            "确认写入后，文件将保存到 tools/ai_installed。",
        ]
        if source.kind == SourceKind.GITHUB:
            warnings.append("GitHub 地址将在准备阶段解析最新 Release 资产。")
        return InstallPlan(
            source=source,
            name=name,
            category=category.strip() or "其他工具",
            destination_name=destination_name,
            recommended_category=recommended_category,
            warnings=warnings,
        )

    def prepare(
        self,
        plan: InstallPlan,
        progress: ProgressCallback | None = None,
    ) -> InstallPlan:
        notify = progress or (lambda _message: None)
        self.cleanup(plan)
        plan.staging_dir = Path(
            tempfile.mkdtemp(prefix="onlytools_", dir=self._ensure_staging_root())
        )
        archive = plan.staging_dir / "package.download"
        try:
            notify("正在解析下载来源…")
            if plan.source.kind == SourceKind.LOCAL_ARCHIVE:
                source_path = plan.source.local_path
                if source_path is None:
                    raise InstallError("本地压缩包路径无效。")
                archive = plan.staging_dir / source_path.name
                shutil.copy2(source_path, archive)
                plan.resolved_url = str(source_path)
            else:
                resolved_url, file_name = self._resolve_remote(plan.source)
                archive = plan.staging_dir / file_name
                plan.resolved_url = resolved_url
                notify(f"正在下载 {file_name}…")
                self._download(resolved_url, archive, notify)

            plan.archive_path = archive
            plan.download_size = archive.stat().st_size
            plan.sha256 = self._sha256(archive)
            notify("正在检查并安全解压…")
            extracted = plan.staging_dir / "payload"
            extracted.mkdir()
            plan.extracted_files ,plan.extracted_size =self._safe_extract(
                archive, extracted
            )
            plan.payload_root = self._collapse_single_root(extracted)
            notify("正在推断可启动入口…")
            plan.candidates = self._find_candidates(plan.payload_root, plan.name)
            if not plan.candidates:
                raise InstallError(
                    "安装包已解压，但没有发现 EXE、Python、JAR、BAT、CMD 或 PowerShell 入口。"
                )
            notify("安装计划已准备完成，等待确认。")
            return plan
        except Exception:
            self.cleanup(plan)
            raise

    def commit(
        self,
        plan: InstallPlan,
        candidate: EntryCandidate,
        *,
        name: str | None = None,
        category: str | None = None,
        scope: str = "full",
    ) -> dict:
        if plan.payload_root is None or not plan.payload_root.exists():
            raise InstallError("安装暂存内容已失效，请重新生成计划。")
        if candidate not in plan.candidates:
            raise InstallError("选择的入口不属于当前安装计划。")

        final_name = self._display_name(name or plan.name)
        final_category = str(category or plan.category).strip() or "其他工具"
        destination = (
            self.tools_root / "ai_installed" / self._safe_component(plan.destination_name)
        )
        if destination.exists():
            raise InstallError(f"目标目录已存在：{destination}")

        entry_source = (plan.payload_root / candidate.relative_path).resolve()
        try:
            entry_source.relative_to(plan.payload_root.resolve())
        except ValueError as exc:
            raise InstallError("入口路径越过安装包边界。") from exc
        if not entry_source.is_file():
            raise InstallError("选择的入口文件不存在。")
        if scope not in ("full","entry_dir"):
            raise InstallError("未知安装范围。")
        scope_source =(
            entry_source .parent if scope =="entry_dir"else plan .payload_root
        )
        if scope_source ==plan .payload_root :
            scope ="full"
            installed_relative =Path (candidate .relative_path )
        else :
            installed_relative =Path (entry_source .name )
        installed_files ,installed_size =self ._tree_stats (scope_source )

        snapshot = self.repository.load()
        if any(
            str(item.get("name", "")).strip().casefold() == final_name.casefold()
            for item in snapshot.tools
        ):
            raise InstallError(f"工具名称“{final_name}”已经存在。")

        destination.parent.mkdir(parents=True, exist_ok=True)
        moved = False
        try:
            shutil.move(
                self ._io_path (scope_source ),
                self ._io_path (destination )
            )
            moved = True
            installed_entry =destination /installed_relative
            tool = {
                "name": final_name,
                "category": final_category,
                "type": candidate.tool_type,
                "description": f"由 OnlyTools AI 安装引擎导入 · SHA256 {plan.sha256[:12]}",
                "weight": 0,
                "path": str(installed_entry),
                "params": "",
                "url": "",
                "tags": ["AI安装"],
                "group": "AI Installed",
                "install_source": plan.resolved_url or plan.source.original,
                "install_sha256": plan.sha256,
                "install_root": str(destination),
                "install_scope": scope,
                "install_size": installed_size,
                "install_files": installed_files,
                "installed_at": datetime.now(timezone.utc).isoformat(),
            }
            tool["params"] = self.command_for_candidate(candidate)
            categories = list(snapshot.categories)
            if final_category not in categories:
                categories.append(final_category)
            self.repository.save(
                list(snapshot.tools) + [tool],
                categories,
                expected=snapshot,
            )
            self.cleanup(plan)
            return tool
        except Exception as exc:
            if moved and destination.exists():
                rollback = plan.staging_dir / "payload_rollback"
                try:
                    shutil.move(str(destination), str(rollback))
                    plan.payload_root = rollback
                except OSError:
                    pass
            if isinstance(exc, InstallError):
                raise
            raise InstallError(f"写入工具箱失败，已尝试回滚：{exc}") from exc

    @staticmethod
    def infer_category(name: str, source: str = "") -> str:
        text = f"{name} {source}".casefold()
        rules = (
            (("webshell", "蚁剑", "哥斯拉", "shell管理"), "WebShell管理工具"),
            (("免杀", "bypass", "shellcode", "veil"), "免杀工具"),
            (("burp", "proxy", "抓包", "mitm"), "抓包与代理工具"),
            (("爆破", "hydra", "brute", "medusa"), "爆破工具"),
            (("post", "后渗透", "mimikatz", "beacon"), "后渗透工具"),
            (("scan", "scanner", "nmap", "goby", "fscan", "漏洞"), "漏洞扫描与利用工具"),
            (("exploit", "poc", "exp", "利用"), "框架漏洞利用工具"),
            (("proxy", "repeater"), "抓包与代理工具"),
        )
        for tokens, category in rules:
            if any(token in text for token in tokens):
                return category
        return "其他工具"

    @staticmethod
    def command_for_candidate(candidate: EntryCandidate) -> str:
        path = candidate.relative_path.replace("/", "\\")
        suffix = Path(path).suffix.casefold()
        quoted = f'"{path}"'
        if suffix == ".py":
            return f'python {quoted}'
        if suffix == ".jar":
            return f'java -jar {quoted}'
        if suffix == ".ps1":
            return f'powershell -ExecutionPolicy Bypass -File {quoted}'
        return quoted

    def cleanup(self, plan: InstallPlan) -> None:
        staging = plan.staging_dir
        if staging and staging.exists():
            self ._remove_tree (staging )
        plan.staging_dir = None
        plan.payload_root = None
        plan.archive_path = None

    def _resolve_remote(self, source: InstallSource) -> tuple[str, str]:
        if source.kind == SourceKind.ARCHIVE_URL:
            name = Path(unquote(urlparse(source.url).path)).name
            self._ensure_archive_name(name)
            return source.url, name
        if source.kind != SourceKind.GITHUB:
            raise InstallError("不支持的远程来源。")

        path = urlparse(source.url).path
        if "/releases/download/" in path:
            name = Path(unquote(path)).name
            self._ensure_archive_name(name)
            return source.url, name

        api_url = (
            f"https://api.github.com/repos/{source.github_owner}/"
            f"{source.github_repo}/releases/latest"
        )
        try:
            payload = self._read_json(api_url)
        except InstallError as exc:
            raise InstallError(
                "无法解析 GitHub 最新 Release。请改用具体 Release 压缩包直链。"
            ) from exc
        assets = payload.get("assets", []) if isinstance(payload, dict) else []
        candidates = []
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name", ""))
            url = str(asset.get("browser_download_url", ""))
            if url.startswith("https://") and self._is_archive(name):
                candidates.append((self._asset_score(name), name, url))
        if not candidates:
            raise InstallError(
                "该 GitHub Release 没有可识别的 ZIP/TAR.GZ 资产，请提供具体下载链接。"
            )
        _, name, url = max(candidates)
        return url, name

    def _read_json(self, url: str) -> dict:
        request = Request(
            url,
            headers={
                "User-Agent": "OnlyTools-AI-Installer/1.0",
                "Accept": "application/vnd.github+json",
            },
        )
        try:
            with urlopen(request, timeout=20) as response:
                if not str(response.geturl()).startswith("https://"):
                    raise InstallError("远程服务重定向到了非 HTTPS 地址。")
                return json.loads(response.read(4 * 1024 * 1024))
        except InstallError:
            raise
        except Exception as exc:
            raise InstallError(f"访问 GitHub API 失败：{exc}") from exc

    def _download(
        self,
        url: str,
        destination: Path,
        notify: ProgressCallback,
    ) -> None:
        request = Request(url, headers={"User-Agent": "OnlyTools-AI-Installer/1.0"})
        try:
            with urlopen(request, timeout=30) as response:
                final_url = str(response.geturl())
                if not final_url.startswith("https://"):
                    raise InstallError("下载重定向到了非 HTTPS 地址。")
                declared = int(response.headers.get("Content-Length", "0") or 0)
                if declared > self.MAX_DOWNLOAD_BYTES:
                    raise InstallError("安装包超过 1 GiB 下载上限。")
                total = 0
                with destination.open("wb") as handle:
                    while chunk := response.read(1024 * 1024):
                        total += len(chunk)
                        if total > self.MAX_DOWNLOAD_BYTES:
                            raise InstallError("安装包超过 1 GiB 下载上限。")
                        handle.write(chunk)
                        if total % (16 * 1024 * 1024) < len(chunk):
                            notify(f"已下载 {total // (1024 * 1024)} MiB…")
        except InstallError:
            destination.unlink(missing_ok=True)
            raise
        except Exception as exc:
            destination.unlink(missing_ok=True)
            raise InstallError(f"下载失败：{exc}") from exc

    def _safe_extract(self, archive: Path, destination: Path) -> tuple[int ,int]:
        if zipfile.is_zipfile(archive):
            with zipfile.ZipFile(archive) as package:
                infos = package.infolist()
                stats =self._check_member_limits(
                    (
                        self._decode_zip_name(info),
                        info.file_size,
                        info.compress_size,
                        (info.external_attr >> 16) & 0o170000 == 0o120000,
                    )
                    for info in infos
                )
                for info in infos:
                    decoded_name = self._decode_zip_name(info)
                    target = self._safe_target(destination, decoded_name)
                    if info.is_dir():
                        os.makedirs(self._io_path(target), exist_ok=True)
                        continue
                    os.makedirs(self._io_path(target.parent), exist_ok=True)
                    with package.open(info) as source, open(
                        self._io_path(target), "wb"
                    ) as output:
                        shutil.copyfileobj(source, output)
            return stats

        if tarfile.is_tarfile(archive):
            with tarfile.open(archive, mode="r:*") as package:
                members = package.getmembers()
                stats =self._check_member_limits(
                    (
                        member.name,
                        member.size,
                        max(member.size, 1),
                        member.issym() or member.islnk() or member.isdev(),
                    )
                    for member in members
                )
                for member in members:
                    target = self._safe_target(destination, member.name)
                    if member.isdir():
                        os.makedirs(self._io_path(target), exist_ok=True)
                        continue
                    if not member.isfile():
                        continue
                    os.makedirs(self._io_path(target.parent), exist_ok=True)
                    source = package.extractfile(member)
                    if source is None:
                        continue
                    with source, open(self._io_path(target), "wb") as output:
                        shutil.copyfileobj(source, output)
            return stats
        raise InstallError("文件内容不是受支持的 ZIP 或 TAR.GZ 压缩包。")

    def _check_member_limits(
        self,
        members: Iterable[tuple[str, int, int, bool]],
    ) ->tuple [int ,int]:
        total = 0
        count = 0
        for name, size, compressed, unsafe_type in members:
            count += 1
            if count > self.MAX_ARCHIVE_FILES:
                raise InstallError("压缩包文件数量超过 20,000 个。")
            self._validate_member_name(name)
            if unsafe_type:
                raise InstallError(f"压缩包包含不允许的链接或设备文件：{name}")
            total += max(0, int(size))
            if total > self.MAX_EXTRACTED_BYTES:
                raise InstallError("压缩包解压体积超过 2 GiB。")
            if size > 10 * 1024 * 1024 and compressed > 0:
                if size / compressed > self.MAX_COMPRESSION_RATIO:
                    raise InstallError(f"压缩率异常，疑似压缩炸弹：{name}")
        return count ,total

    @staticmethod
    def _validate_member_name(name: str) -> None:
        normalized = str(name).replace("\\", "/")
        path = PurePosixPath(normalized)
        if (
            not normalized
            or normalized.startswith("/")
            or re.match(r"^[A-Za-z]:", normalized)
            or ".." in path.parts
        ):
            raise InstallError(f"压缩包包含越界路径：{name}")

    def _safe_target(self, destination: Path, name: str) -> Path:
        self._validate_member_name(name)
        target = (destination / str(name).replace("\\", "/")).resolve()
        try:
            target.relative_to(destination.resolve())
        except ValueError as exc:
            raise InstallError(f"压缩包路径越过安装目录：{name}") from exc
        return target

    def _find_candidates(self, root: Path, name: str) -> list[EntryCandidate]:
        candidates = []
        extensions = {
            ".exe": "GUI应用",
            ".jar": "JAVA8",
            ".py": "Python",
            ".bat": "批处理",
            ".cmd": "批处理",
            ".ps1": "PowerShell",
        }
        ignored = {"test", "tests", "docs", "example", "examples", "__pycache__"}
        name_folded = self._safe_component(name).casefold()
        brand_tokens ={
            token .casefold ()for token in re .findall (r"[A-Za-z0-9]{3,}",name )
        }
        for path ,relative ,io_file in self ._iter_files (root ):
            if path.suffix.casefold() not in extensions:
                continue
            if any(part.casefold() in ignored for part in relative.parts[:-1]):
                continue
            suffix = path.suffix.casefold()
            stem = self._safe_component(path.stem).casefold()
            score = {
                ".exe": 80,
                ".jar": 70,
                ".py": 60,
                ".bat": 55,
                ".cmd": 55,
                ".ps1": 50,
            }[suffix]
            reasons = [f"识别为 {extensions[suffix]} 入口"]
            if stem == name_folded:
                score += 35
                reasons.append("文件名与工具名一致")
            elif name_folded and name_folded in stem:
                score += 20
                reasons.append("文件名包含工具名")
            elif stem in brand_tokens :
                score +=30
                reasons .append ("文件名匹配工具品牌")
            if path.name.casefold() in {
                "main.exe", "launcher.exe", "start.exe", "main.py",
                "run.py", "cli.py", "start.bat", "run.bat",
            }:
                score += 18
                reasons.append("常见启动文件名")
            version =self._version_from_path (relative )
            if version is not None :
                version_bonus =min (20 ,sum (version ))
                score +=version_bonus
                reasons .append (
                "路径包含版本 "+ ".".join (str (part )for part in version )
                )
            lowered_parts ={part .casefold ()for part in relative .parts }
            if lowered_parts &{
                "node_modules","resources","resource","vendor","runtime","golib"
            }:
                score -=35
                reasons .append ("位于依赖或运行时目录")
            if any (
                token in path .stem .casefold ()
                for token in (
                    "setup","install","uninstall","update","elevate",
                    "npcap","vc_redist","vcredist"
                )
            ):
                score -=45
                reasons .append ("疑似安装器、更新器或辅助程序")
            if len(relative.parts) == 1:
                score += 10
                reasons.append("位于安装包根目录")
            if suffix == ".py":
                try:
                    with open (
                        io_file ,encoding ="utf-8",errors ="ignore"
                    )as handle :
                        sample =handle .read (128_000 )
                    if "__name__" not in sample and "argparse" not in sample:
                        score -= 20
                        reasons.append("未发现明显命令行入口")
                except OSError:
                    score -= 10
            candidates.append(
                EntryCandidate(
                    relative_path=str(relative).replace("\\", "/"),
                    tool_type=extensions[suffix],
                    score=score,
                    reasons=reasons,
                )
            )
        return sorted(
            candidates,
            key=lambda item: (-item.score, item.relative_path.casefold()),
        )[:30]

    def _iter_files(
        self ,root :Path
    )->Iterable [tuple [Path ,Path ,str ]]:
        io_root =self ._io_path (root )
        for current ,_directories ,files in os .walk (io_root ):
            for file_name in files :
                io_file =os .path .join (current ,file_name )
                relative_text =os .path .relpath (io_file ,io_root )
                relative =Path (relative_text )
                yield root /relative ,relative ,io_file

    def scope_stats(
        self ,plan :InstallPlan ,candidate :EntryCandidate ,scope :str
    )->tuple [int ,int ]:
        if plan .payload_root is None :
            return 0 ,0
        if scope =="full":
            return plan .extracted_files ,plan .extracted_size
        entry =(plan .payload_root /candidate .relative_path ).resolve ()
        return self ._tree_stats (entry .parent )

    def _tree_stats(self ,root :Path )->tuple [int ,int ]:
        count =total =0
        for _logical ,_relative ,io_file in self ._iter_files (root ):
            try :
                total +=os .path .getsize (io_file )
                count +=1
            except OSError :
                continue
        return count ,total

    def _ensure_staging_root(self) -> Path:
        self.staging_root.mkdir(parents=True, exist_ok=True)
        return self.staging_root

    @classmethod
    def _clean_url(cls, url: str) -> str:
        return url.rstrip("),.;]}").strip()

    @classmethod
    def _is_archive(cls, name: str) -> bool:
        lowered = str(name).lower()
        return any(lowered.endswith(suffix) for suffix in cls.ARCHIVE_SUFFIXES)

    @classmethod
    def _ensure_archive_name(cls, name: str) -> None:
        if not cls._is_archive(unquote(str(name))):
            raise InstallError("当前仅支持 ZIP、TAR.GZ 和 TGZ 安装包。")

    @staticmethod
    def _archive_stem(name: str) -> str:
        lowered = name.lower()
        if lowered.endswith(".tar.gz"):
            return name[:-7]
        if lowered.endswith(".tgz"):
            return name[:-4]
        return Path(name).stem

    @staticmethod
    def _display_name(value: str) -> str:
        text = re.sub(r"[-_]+", " ", str(value or "")).strip()
        return text or "Imported Tool"

    @staticmethod
    def _safe_component(value: str) -> str:
        text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(value or "")).strip(" .")
        text = re.sub(r"\s+", "_", text)
        if not text:
            text = "imported_tool"
        if text.upper() in {
            "CON", "PRN", "AUX", "NUL",
            *(f"COM{i}" for i in range(1, 10)),
            *(f"LPT{i}" for i in range(1, 10)),
        }:
            text = "_" + text
        return text[:80]

    @staticmethod
    def _collapse_single_root(root: Path) -> Path:
        children = list(root.iterdir())
        if len(children) == 1 and children[0].is_dir():
            return children[0]
        return root

    @staticmethod
    def _sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
        return digest.hexdigest().upper()

    @staticmethod
    def _decode_zip_name(info: zipfile.ZipInfo) -> str:
        name =info .filename
        if info .flag_bits &0x800 :
            return name
        for encoding in ("cp437","latin1"):
            try :
                repaired =name .encode (encoding ).decode ("gbk")
            except (UnicodeEncodeError ,UnicodeDecodeError ):
                continue
            if re .search (r"[\u4e00-\u9fff]",repaired ):
                return repaired
        return name

    @staticmethod
    def _version_from_path(path: Path) -> tuple[int ,... ]|None:
        match =re .search (
        r"(?:^|[^a-z0-9])v?(\d+)\.(\d+)(?:\.(\d+))?",
        str (path ),re .IGNORECASE
        )
        if not match :
            return None
        return tuple (
        int (part )for part in match .groups ()if part is not None
        )

    @staticmethod
    def _io_path(path: Path | str) -> str:
        text =str (Path (path ).absolute ())
        if os .name !="nt"or text .startswith ("\\\\?\\"):
            return text
        if text .startswith ("\\\\"):
            return "\\\\?\\UNC\\"+text .lstrip ("\\")
        return "\\\\?\\"+text

    @classmethod
    def _remove_tree(cls ,path :Path |str )->None:
        root =cls ._io_path (path )
        if not os .path .exists (root ):
            return
        for current ,directories ,files in os .walk (
            root ,topdown =False
        ):
            for file_name in files :
                try :
                    os .unlink (os .path .join (current ,file_name ))
                except OSError :
                    pass
            for directory in directories :
                try :
                    os .rmdir (os .path .join (current ,directory ))
                except OSError :
                    pass
        try :
            os .rmdir (root )
        except OSError :
            pass

    @staticmethod
    def _asset_score(name: str) -> int:
        lowered = name.lower()
        score = 0
        if "windows" in lowered or "win" in lowered:
            score += 50
        if "amd64" in lowered or "x86_64" in lowered or "x64" in lowered:
            score += 30
        if lowered.endswith(".zip"):
            score += 15
        if any(token in lowered for token in ("linux", "darwin", "macos", "arm64")):
            score -= 80
        if any(token in lowered for token in ("checksum", "source", "symbols")):
            score -= 40
        return score
