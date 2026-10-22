"""用实际 WindBot DLL 验证三类 .q/.a 契约；假模型秒答，不联机、不调用模型服务。"""
from pathlib import Path
import argparse
import asyncio
import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from duel.brain_bridge import BrainBridge, parse_question
from duel.cards import CardDatabase
from duel.combo_knowledge import file_fingerprint, load_knowledge


SDK = "mcr.microsoft.com/dotnet/sdk@sha256:738f72aff955d5c5690e06b6fc8ecd1b90ead564099a257ac528ff720b8da85f"


async def check(args, work: Path) -> dict:
    runtime = args.windbot_dir.resolve()
    database_path = args.card_db.resolve()
    probe = work / "probe"
    shutil.copytree(ROOT / "tools/windbot_contract", probe)
    container = "xiaolan-contract-" + uuid.uuid4().hex[:12]
    if args.docker:
        common = ["docker", "run", "--rm", "--pull=never", "--network=none", "--cpus=1", "--memory=1g", "--cap-drop=ALL", "--cap-add=DAC_OVERRIDE", "--security-opt=no-new-privileges", "-e", "DOTNET_CLI_HOME=/tmp", "-e", "DOTNET_CLI_TELEMETRY_OPTOUT=1", "-e", "LD_LIBRARY_PATH=/runtime", "-v", f"{runtime}:/runtime:ro", "-v", f"{database_path}:/cards.cdb:ro", "-v", f"{work}:/work", "-w", "/work"]
        # 工作目录本身仅维护者可访问；让临时子目录可被宿主用户清理。
        build = common + ["--name", container + "-build", SDK, "sh", "-c", 'umask 000; exec dotnet "$@"', "dotnet", "build", "probe/Probe.csproj", "-c", "Release", "-o", "out", "-p:WindBotRuntimeDir=/runtime", "--ignore-failed-sources"]
        command = common + ["--name", container + "-run", SDK, "dotnet", "/work/out/Probe.dll", "/work/brain", "/cards.cdb"]
    else:
        build = ["dotnet", "build", str(probe / "Probe.csproj"), "-c", "Release", "-o", str(work / "out"), f"-p:WindBotRuntimeDir={runtime}", "--ignore-failed-sources"]
        command = ["dotnet", str(work / "out/Probe.dll"), str(work / "brain"), str(database_path)]
    with CardDatabase(database_path) as database:
        book = load_knowledge(args.knowledge_dir, database)
        if book is None:
            raise ValueError("知识没有绑定这份卡库，先运行 validate_knowledge.py")
        try:
            built = await asyncio.create_subprocess_exec(*build, cwd=str(work), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
            try:
                output, _ = await asyncio.wait_for(built.communicate(), timeout=90)
            except asyncio.TimeoutError:
                built.kill()
                await built.communicate()
                raise ValueError("契约探针构建超时")
            if built.returncode:
                raise ValueError("契约探针构建失败：\n" + output.decode("utf-8", errors="replace")[-3000:])
            prefix = work / "brain"
            samples = []
            async def generate(prompt):
                question = parse_question(Path(str(prefix) + ".q").read_text(encoding="utf-8-sig"))
                if question is None:
                    return None
                samples.append({"kind": question["kind"], "knowledge_present": "【本地 Combo 参考资料" in prompt})
                return "1,2" if question["kind"] == "select_card" else "1"
            bridge = BrainBridge(prefix=prefix, generate=generate, card_db=database, timeout=1.0, poll_interval=0.005, combo_knowledge=book)
            task = asyncio.create_task(bridge.run())
            process = None
            try:
                environment = os.environ.copy()
                if not args.docker:
                    environment["LD_LIBRARY_PATH"] = str(runtime) + os.pathsep + environment.get("LD_LIBRARY_PATH", "")
                process = await asyncio.create_subprocess_exec(*command, cwd=str(work), env=environment, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
                output, _ = await asyncio.wait_for(process.communicate(), timeout=25)
            finally:
                if process is not None and process.returncode is None:
                    process.kill()
                    await process.communicate()
                bridge.stop()
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            lines = output.decode("utf-8", errors="replace").splitlines()
            payload = next((line.partition("=")[2] for line in lines if line.startswith("CONTRACT_RESULT=")), None)
            if process.returncode or payload is None:
                raise ValueError("实际 DLL 问答失败：\n" + "\n".join(lines[-12:]))
            result = json.loads(payload)
            result.update(stats=bridge.stats.as_dict(), samples=samples, knowledge_revision=book.revision, model_calls=0, game_server_connections=0)
            if result["windbot_sha256"] != file_fingerprint(runtime / "WindBot.dll"):
                raise ValueError("探针加载的 DLL 与指定文件不同")
            if bridge.stats.answered != 3 or bridge.stats.knowledge_injected != 3 or not all(item["knowledge_present"] for item in samples):
                raise ValueError("三类实际 DLL 问答没有全部完成知识注入")
            return result
        finally:
            if args.docker:
                # 只清理本次 UUID 命名的两个临时容器，不接触现有服务。
                subprocess.run(["docker", "rm", "-f", container + "-build", container + "-run"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--windbot-dir", type=Path, required=True)
    parser.add_argument("--card-db", type=Path, required=True)
    parser.add_argument("--knowledge-dir", type=Path, default=ROOT / "knowledge")
    parser.add_argument("--docker", action="store_true", help="使用本机已缓存的固定 .NET SDK 镜像，禁用容器网络")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory(prefix="xiaolan-brain-contract-") as temporary:
            result = asyncio.run(check(args, Path(temporary)))
        text = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            args.output.write_text(text, encoding="utf-8")
        print(text)
        return 0
    except (OSError, ValueError, asyncio.TimeoutError) as exc:
        print("FAIL " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
