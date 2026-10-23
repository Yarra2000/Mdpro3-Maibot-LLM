"""Build an independent Linux response-replay runtime from pinned source archives.

Does not download dependencies or modify an existing client. Provide the card
database and a flat ZIP of the trusted client Lua scripts separately.
"""
from pathlib import Path
import argparse,hashlib,json,shutil,subprocess,sys,tarfile,tempfile

CORE_COMMIT='3209cd866a55e8501a0ed358d3064d9ae0ae6b30'
LUA_VERSION='5.4.8'


def digest(path):
    value=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):value.update(block)
    return value.hexdigest()


def extract(path,target,expected):
    if digest(path)!=expected:raise ValueError('Source archive SHA256 mismatch')
    target.mkdir()
    with tarfile.open(path) as archive:
        members=archive.getmembers()
        if any(not (m.isfile() or m.isdir()) or Path(m.name).is_absolute() or '..' in Path(m.name).parts for m in members):
            raise ValueError('Unsafe source archive member')
        if sum(m.size for m in members)>32*1024*1024:raise ValueError('Source archive too large')
        archive.extractall(target)
    roots=list(target.iterdir())
    if len(roots)!=1 or not roots[0].is_dir():raise ValueError('Unexpected source layout')
    return roots[0]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('core-source','lua-source','cards','scripts','output'):parser.add_argument('--'+name,type=Path,required=True)
    args=parser.parse_args()
    if sys.platform!='linux':raise ValueError('Build on Linux with g++ installed')
    if args.output.exists():raise ValueError('Output directory already exists; choose a new directory')
    source_manifest=json.loads((Path(__file__).resolve().parents[1]/'dependency-notes/replay-core-sources.json').read_text())
    assert source_manifest['core_commit']==CORE_COMMIT and source_manifest['lua_version']==LUA_VERSION
    with tempfile.TemporaryDirectory(prefix='ygo-replay-core-build-') as temporary:
        workspace=Path(temporary)
        core=extract(args.core_source,workspace/'core',source_manifest['core_archive_sha256'])
        lua=extract(args.lua_source,workspace/'lua',source_manifest['lua_archive_sha256'])/'src'
        objects=workspace/'objects';objects.mkdir()
        for source in sorted(lua.glob('*.c')):
            if source.name in ('lua.c','luac.c'):continue
            # The OCG headers consume the Lua C++ ABI, so compile Lua as C++ too.
            subprocess.run(['g++','-x','c++','-std=c++14','-O2','-fPIC','-DLUA_USE_LINUX','-I'+str(lua),'-c',str(source),'-o',str(objects/(source.stem+'.o'))],check=True)
        library=workspace/'libocgcore.so'
        subprocess.run(['g++','-std=c++14','-O2','-fPIC','-shared','-DOCGCORE_EXPORT_FUNCTIONS','-DLUA_USE_LINUX','-Wl,--no-undefined','-I'+str(lua)]
                       +[str(p) for p in sorted(core.glob('*.cpp'))]+[str(p) for p in sorted(objects.glob('*.o'))]
                       +['-o',str(library),'-ldl','-lm'],check=True)
        manifest={'abi':'legacy80-v2','protocol':0x1362,'core_source_commit':CORE_COMMIT,'lua_version':LUA_VERSION}
        args.output.mkdir(parents=True)
        for key,source,name in [('library',library,'libocgcore.so'),('cards',args.cards,'cards.cdb'),('scripts',args.scripts,'scripts.zip')]:
            shutil.copyfile(source,args.output/name)
            manifest[key]={'file':name,'sha256':digest(args.output/name)}
        (args.output/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print(json.dumps({'status':'built','output':str(args.output),'manifest':manifest}))


if __name__=='__main__':main()
