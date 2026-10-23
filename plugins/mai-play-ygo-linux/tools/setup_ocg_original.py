"""Cache stock upstream resources and optional rendering dependencies outside source."""
from pathlib import Path
import argparse
import importlib.util
import json
import shutil
import subprocess
import sys


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir',type=Path,required=True,help='MaiBot data/plugins/mai-play-ygo-linux directory')
    parser.add_argument('--skip-dependencies',action='store_true')
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[1]
    if not args.skip_dependencies:
        installer=[sys.executable,'-m','pip'] if importlib.util.find_spec('pip') else [shutil.which('uv') or 'uv','pip']
        subprocess.run([*installer,'install','--target',str(args.data_dir/'ocgbot/python'),
                        '-r',str(root/'requirements-ocg-original.txt')],check=True)
    # Load only resource resolution; setup does not start a plugin or send messages.
    spec=importlib.util.spec_from_file_location('ocg_asset_setup',root/'plugin.py',submodule_search_locations=[str(root)])
    module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module
    assets_module=importlib.import_module('ocg_asset_setup.ocg_legacy.assets')
    assets=assets_module.LegacyAssets(args.data_dir)
    entries=json.loads((root/'ocg_legacy/assets.json').read_text(encoding='utf-8'))
    for index,name in enumerate(entries,1):
        assets.ensure(name)
        print(f'[{index}/{len(entries)}] {name}',flush=True)


if __name__=='__main__':main()
