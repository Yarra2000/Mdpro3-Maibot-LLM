"""只读生成 Linux 运行依赖清单；不启动客户端、不写配置、不输出密钥。"""
from pathlib import Path
from typing import Any, Dict, Optional
import argparse
import hashlib
import importlib.metadata
import json
import platform
import sys
import tomllib


def digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def file_record(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {"exists": False}
    return {"exists": True, "bytes": path.stat().st_size, "sha256": digest(path)}


def package_version(name: str):
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def resolve(root: Path, value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else root / path


def collect(root: Path, host_root: Optional[Path] = None) -> Dict[str, Any]:
    root = root.resolve()
    host_root = host_root.resolve() if host_root else None
    config_path = root / "config.toml"
    production_config = config_path.is_file()
    if not production_config:
        config_path = root / "config.toml.example"
    config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    manifest = json.loads((root / "_manifest.json").read_text(encoding="utf-8"))
    remote = config.get("remote", {})
    paths = config.get("paths", {})
    remote_mode = bool(remote.get("enabled", False))
    executable = str((remote if remote_mode else paths).get("windbot_executable", ""))
    selected = resolve(root, executable) if executable else None
    if not remote_mode and paths.get("windbot_src_dir"):
        built = resolve(root, str(paths["windbot_src_dir"])) / "bin/Release/WindBot.exe"
        if built.is_file():
            selected = built
    files = {}
    wanted = [
        "clients/ygopro/libygoserver.so", "clients/ygopro/libocgcore.so",
        "clients/ygopro/libsqlite3.so", "clients/ygopro/cards.cdb",
        "clients/ygopro/strings.conf", "clients/ygopro/Data/lflist.conf",
        "clients/ygopro/Data/script.zip", "clients/ygopro/Data/locales/zh-CN/cards.cdb",
    ]
    for client in ["windbot", "windbot-0x1362"]:
        wanted.extend(f"clients/{client}/{name}" for name in [
            "WindBot", "WindBot.dll", "WindBot.runtimeconfig.json", "WindBot.deps.json",
            "cards.cdb", "libsqlite3.so", "libcoreclr.so", "LICENSE", "BUILD.md", "README.md",
        ])
    wanted.extend(p.relative_to(root).as_posix() for p in sorted((root / "executors").glob("*")) if p.is_file())
    for relative in wanted:
        files[relative] = file_record(root / relative)
    selected_record = file_record(selected) if selected else {"exists": False}
    if selected:
        try:
            selected_record["location"] = selected.relative_to(root).as_posix()
        except ValueError:
            selected_record["location"] = "external/" + selected.name
    host = {"project_version": None, "requires_python": None}
    if host_root and (host_root / "pyproject.toml").is_file():
        project = tomllib.loads((host_root / "pyproject.toml").read_text(encoding="utf-8")).get("project", {})
        host = {"project_version": project.get("version"), "requires_python": project.get("requires-python")}
    client_metadata = {}
    for client in ["windbot", "windbot-0x1362"]:
        path = root / "clients" / client / "WindBot.runtimeconfig.json"
        options = json.loads(path.read_text(encoding="utf-8")).get("runtimeOptions", {}) if path.is_file() else {}
        client_metadata[client] = {"tfm": options.get("tfm"), "framework": options.get("framework"), "included_frameworks": options.get("includedFrameworks")}
    database_names = ["clients/ygopro/cards.cdb", "clients/windbot/cards.cdb", "clients/windbot-0x1362/cards.cdb"]
    database_hashes = [files[name].get("sha256") for name in database_names]
    return {
        "format_version": 1,
        "read_only": True,
        "platform": {"system": platform.system(), "machine": platform.machine(), "python": platform.python_version()},
        "plugin": {"id": manifest.get("id"), "version": manifest.get("version"), "host_range": manifest.get("host_application"), "sdk_range": manifest.get("sdk")},
        "host": host,
        "packages": {name: package_version(name) for name in ["maibot-plugin-sdk", "Pillow", "pytest", "pytest-asyncio", "playwright"]},
        "configuration": {
            "source": "config.toml" if production_config else "config.toml.example",
            "production_file_observed": production_config,
            "mode": "public_0x1362" if remote_mode else "local_0x1361",
            "plugin_enabled": bool(config.get("plugin", {}).get("enabled", False)),
            "brain_idle_choice": bool(config.get("duel", {}).get("brain_idle_choice", False)),
            "training_enabled": bool(config.get("training", {}).get("enabled", False)),
            "webui_enabled": bool(config.get("webui", {}).get("enabled", False)),
        },
        "selected_executable": selected_record,
        "client_metadata": client_metadata,
        "files": files,
        "card_databases_equal": len(set(database_hashes)) == 1 if all(database_hashes) else None,
        "limits": ["配置为磁盘快照，不证明进程已加载该配置。", "files 记录默认目录；自定义路径仅额外采集所选可执行文件。", "协议与补丁能力仍需受控对局验证；哈希只标识文件。", "未采集密码、模型 Key、面板密钥、聊天记录或运行期数据库。"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plugin-root", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--host-root", type=Path)
    parser.add_argument("--output", type=Path, help="可选；不填时只向 stdout 输出 JSON")
    args = parser.parse_args()
    result = json.dumps(collect(args.plugin_root, args.host_root), ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(result + "\n", encoding="utf-8")
    else:
        print(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
