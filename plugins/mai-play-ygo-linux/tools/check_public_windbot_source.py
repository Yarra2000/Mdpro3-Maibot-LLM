"""核对公共服补丁重建后的源码；只读检查，不执行构建或部署。"""
from pathlib import Path, PurePosixPath
from typing import Any, Dict
import argparse
import hashlib
import json


MANIFEST = Path(__file__).resolve().parents[1] / "executors/public-linux-source-manifest.json"


def with_board_snapshot(base: Dict[str, Any], overlay: Dict[str, Any]) -> Dict[str, Any]:
    """保留历史基线，严格校验增量补丁前后文件身份。"""
    if overlay.get("format_version") != 1 or overlay.get("base_patch_sha256") != base.get("patch_sha256"):
        raise ValueError("局面补丁不匹配公共服源码基线")
    entries = {entry["path"]: dict(entry) for entry in base["files"]}
    seen = set()
    for entry in overlay["files"]:
        path = entry["path"]
        relative = PurePosixPath(path)
        if relative.is_absolute() or ".." in relative.parts or path in seen:
            raise ValueError("局面补丁清单路径无效或重复")
        seen.add(path)
        before = entries[path]["sha256_lf"] if path in entries else None
        if entry.get("before_sha256_lf") != before:
            raise ValueError("局面补丁的前置文件哈希不匹配")
        after = entry["sha256_lf"]
        if not isinstance(after, str) or len(after) != 64 or any(ch not in "0123456789abcdef" for ch in after):
            raise ValueError("局面补丁的输出哈希无效")
        entries[path] = {"path": path, "sha256_lf": after}
    return {**base, "files": list(entries.values())}


def check_source(root: Path, manifest: Dict[str, Any]) -> Dict[str, Any]:
    root = root.resolve()
    expected = {}
    for entry in manifest["files"]:
        relative = PurePosixPath(entry["path"])
        if relative.is_absolute() or ".." in relative.parts or entry["path"] in expected:
            raise ValueError("源码清单路径无效或重复")
        expected[entry["path"]] = entry["sha256_lf"]
    missing, changed = [], []
    for relative, expected_hash in expected.items():
        path = root / relative
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError("源码清单指向符号链接或目录外")
        if not path.is_file():
            missing.append(relative)
        elif hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() != expected_hash:
            changed.append(relative)
    unexpected = []
    excluded = {".git", "obj", "bin", "BotWrapper"}
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if relative.parts[0] in excluded or not path.is_file():
            continue
        if path.suffix.lower() in {".cs", ".csproj", ".props", ".targets", ".resx", ".config"} or path.name == "global.json":
            if relative.as_posix() not in expected:
                unexpected.append(relative.as_posix())
    return {"expected_files": len(expected), "missing": sorted(missing), "changed": sorted(changed), "unexpected_build_inputs": sorted(unexpected)}


def with_turn_effects(base: Dict[str, Any], board: Dict[str, Any], ledger: Dict[str, Any]) -> Dict[str, Any]:
    """第三层绑定原有局面补丁，保留两层历史文件及其哈希不变。"""

    board_source = with_board_snapshot(base, board)
    parent = {**board_source, "patch_sha256": board["patch_sha256"]}
    result = with_board_snapshot(parent, ledger)
    return {**result, "patch_sha256": ledger["patch_sha256"]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_root", type=Path)
    parser.add_argument("--board-snapshot", action="store_true", help="检查额外应用实时局面补丁后的源码")
    parser.add_argument("--turn-effects", action="store_true", help="检查三层补丁后的源码（包括完整本回合效果台账）")
    args = parser.parse_args()
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    patch = MANIFEST.with_name("public-linux-full-control.patch")
    if hashlib.sha256(patch.read_bytes()).hexdigest() != manifest["patch_sha256"]:
        parser.error("完整补丁与清单哈希不一致")
    if args.board_snapshot or args.turn_effects:
        overlay = json.loads(MANIFEST.with_name("public-board-snapshot-manifest.json").read_text(encoding="utf-8"))
        overlay_patch = MANIFEST.with_name("public-board-snapshot.patch")
        if hashlib.sha256(overlay_patch.read_bytes()).hexdigest() != overlay["patch_sha256"]:
            parser.error("局面补丁与清单哈希不一致")
        if args.turn_effects:
            ledger = json.loads(MANIFEST.with_name("turn-effect-ledger-manifest.json").read_text(encoding="utf-8"))
            ledger_patch = MANIFEST.with_name("turn-effect-ledger.patch")
            if hashlib.sha256(ledger_patch.read_bytes()).hexdigest() != ledger["patch_sha256"]:
                parser.error("本回合效果台账补丁与清单哈希不一致")
            manifest = with_turn_effects(manifest, overlay, ledger)
        else:
            manifest = with_board_snapshot(manifest, overlay)
    result = check_source(args.source_root, manifest)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(bool(result["missing"] or result["changed"] or result["unexpected_build_inputs"]))


if __name__ == "__main__":
    raise SystemExit(main())
