"""核对公共服补丁重建后的源码；只读检查，不执行构建或部署。"""
from pathlib import Path, PurePosixPath
from typing import Any, Dict
import argparse
import hashlib
import json


MANIFEST = Path(__file__).resolve().parents[1] / "executors/public-linux-source-manifest.json"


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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_root", type=Path)
    args = parser.parse_args()
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    patch = MANIFEST.with_name("public-linux-full-control.patch")
    if hashlib.sha256(patch.read_bytes()).hexdigest() != manifest["patch_sha256"]:
        parser.error("完整补丁与清单哈希不一致")
    result = check_source(args.source_root, manifest)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(bool(result["missing"] or result["changed"] or result["unexpected_build_inputs"]))


if __name__ == "__main__":
    raise SystemExit(main())
