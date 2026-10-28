"""在单独克隆的固定上游提交中应用公共服补丁及实时局面增量，核对全部构建输入。"""

from pathlib import Path

import argparse
import hashlib
import json
import subprocess

from check_public_windbot_source import MANIFEST, check_source, with_board_snapshot, with_turn_effects


def prepare(root: Path, *, include_turn_effects: bool = True) -> dict:
    root = root.resolve()
    base = json.loads(MANIFEST.read_text(encoding="utf-8"))
    head = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
    if head != base["upstream_reconstruction_base"]:
        raise ValueError("不是固定的上游重建提交；请另建临时克隆，不能使用运行目录")
    # 拒绝已有 tracked/untracked 更改，不覆盖开发者自己的源码。
    if subprocess.check_output(["git", "-C", str(root), "status", "--porcelain"], text=True).strip():
        raise ValueError("上游克隆不干净，拒绝应用补丁")
    overlay = json.loads(MANIFEST.with_name("public-board-snapshot-manifest.json").read_text(encoding="utf-8"))
    expected = [base, with_board_snapshot(base, overlay)]
    patches = [(MANIFEST.with_name("public-linux-full-control.patch"), base["patch_sha256"]), (MANIFEST.with_name("public-board-snapshot.patch"), overlay["patch_sha256"])]
    if include_turn_effects:
        ledger = json.loads(MANIFEST.with_name("turn-effect-ledger-manifest.json").read_text(encoding="utf-8"))
        expected.append(with_turn_effects(base, overlay, ledger))
        patches.append((MANIFEST.with_name("turn-effect-ledger.patch"), ledger["patch_sha256"]))
    for path, digest in patches:
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("补丁文件哈希不符：" + path.name)
    for path in root.rglob("*"):
        if path.is_file() and ".git" not in path.relative_to(root).parts and path.suffix.lower() in {".cs", ".csproj", ".config"}:
            content = path.read_bytes()
            if b"\r\n" in content:
                path.write_bytes(content.replace(b"\r\n", b"\n"))
    for index, (path, _) in enumerate(patches):
        subprocess.run(["git", "-C", str(root), "apply", "--check", str(path)], check=True)
        subprocess.run(["git", "-C", str(root), "apply", str(path)], check=True)
        result = check_source(root, expected[index])
        if any(result[key] for key in ("missing", "changed", "unexpected_build_inputs")):
            raise ValueError("构建源码与清单不一致：" + json.dumps(result, ensure_ascii=False))
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_root", type=Path)
    parser.add_argument("--board-only", action="store_true", help="仅重建历史两层补丁，不应用本回合效果台账")
    args = parser.parse_args()
    try:
        print(json.dumps(prepare(args.source_root, include_turn_effects=not args.board_only), ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print("FAIL " + str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
