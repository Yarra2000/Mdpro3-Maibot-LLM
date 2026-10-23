"""Launch bounded native reconstruction without loading OCG into the bot process."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile

from .yrp import decode_yrp


def reconstruct_yrp(data, engine_dir, expected_cards=None):
    from .combo_knowledge import file_fingerprint
    recording = decode_yrp(data)
    if recording.version != 0x1362 or len(recording.seeds) != 8:
        raise ValueError('暂仅支持已验证的0x1362 YRP2录像')
    root = Path(engine_dir)
    manifest = json.loads((root / 'manifest.json').read_text())
    if expected_cards is None or file_fingerprint(Path(expected_cards)) != manifest['cards']['sha256']:
        raise ValueError('录像内核卡库与当前对局卡库不同，暂不启用学习')
    worker = Path(__file__).resolve().parents[1] / 'tools/yrp_replay_worker.py'
    with tempfile.TemporaryDirectory(prefix='ygo-replay-') as temp:
        input_path, output_path = Path(temp)/'input.yrp', Path(temp)/'output.yrp3d'
        input_path.write_bytes(data)
        try:
            result = subprocess.run([sys.executable,str(worker),'--engine-dir',str(root),
                                     '--input',str(input_path),'--output',str(output_path)],
                                    stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=16,
                                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        except subprocess.TimeoutExpired as exc:
            raise ValueError('录像重放超过16秒，未收录本次动作经验') from exc
        try:
            report = json.loads(result.stdout.decode('utf-8').strip().splitlines()[-1])
        except (ValueError,IndexError,UnicodeError):
            raise ValueError('录像重放进程失败，未收录本次动作经验')
        if result.returncode or report.get('status') != 'ok':
            raise ValueError(str(report.get('error') or '录像重放失败')[:150])
        if report.get('synthetic_answers') != 0 or report.get('responses') != len(recording.responses):
            raise ValueError('录像应答核验不完整，未收录动作经验')
        if not output_path.is_file() or output_path.stat().st_size > 20*1024*1024:
            raise ValueError('重放输出异常')
        if file_fingerprint(Path(expected_cards)) != manifest['cards']['sha256']:
            raise ValueError('重放期间对局卡库发生变更，请重试')
        return output_path.read_bytes(), report
