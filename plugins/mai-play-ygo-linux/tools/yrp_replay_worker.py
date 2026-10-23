"""Separate-process entry point; stdin and output paths are supplied by the plugin."""
from pathlib import Path
import argparse,json,sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
parser=argparse.ArgumentParser()
parser.add_argument('--engine-dir',type=Path,required=True)
parser.add_argument('--input',type=Path,required=True)
parser.add_argument('--output',type=Path,required=True)
args=parser.parse_args()
try:
    if sys.platform=='linux':
        import resource
        resource.setrlimit(resource.RLIMIT_CPU,(12,12))
        resource.setrlimit(resource.RLIMIT_AS,(512*1024*1024,512*1024*1024))
        resource.setrlimit(resource.RLIMIT_FSIZE,(22*1024*1024,22*1024*1024))
        resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    from duel.yrp_native import replay
    result=replay(args.input.read_bytes(),args.engine_dir,args.output)
except Exception as exc:
    print(json.dumps({'status':'error','error':str(exc) if isinstance(exc,ValueError) else type(exc).__name__}))
    sys.exit(1)
print(json.dumps({'status':'ok',**result}))
