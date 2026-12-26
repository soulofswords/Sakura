"""Run project tests in a disposable Windows container."""
import os,sys,re,json,shutil,time,importlib.metadata
from pathlib import Path
from agent_box import workspace

EXT={'.py':'Python','.cpp':'C++','.cs':'C#'}
def snapshot(base):
    candidates=[base/p for p in ('main.py','main.cpp','Program.cs','src/main.py','src/main.cpp','src/Program.cs') if (base/p).is_file()]
    if not candidates:return
    if len(candidates)!=1:raise ValueError('Choose one project entry point.')
    entry=candidates[0]
    suffixes={entry.suffix}
    if entry.suffix=='.cpp':suffixes.update(('.hpp','.h','.cc'))
    data={}
    paths=[entry,base/'tests.json']
    if entry.suffix=='.py' and (base/'requirements.txt').exists():paths.append(base/'requirements.txt')
    if entry.suffix=='.cs' and (base/'nuget-lock.txt').exists():paths.append(base/'nuget-lock.txt')
    for directory,dirs,files in os.walk(base):
        parent=Path(directory)
        dirs[:]=[s for s in dirs if re.fullmatch('[a-zA-Z0-9_-]+',s) and s not in ('bin','obj','node_modules','venv','build','dist','__pycache__')]
        if any((parent/s).resolve()!=parent/s for s in dirs):raise ValueError('Linked source folder.')
        for name in files:
            f=parent/name
            if f!=entry and f.suffix in suffixes:paths.append(f)
        if len(paths)>1024:raise ValueError('Maximum 1024 source and test files.')
    total=0
    for f in paths:
        if not re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9_.-]*',f.name) or f.resolve()!=f or not f.is_file():raise ValueError('Expected ordinary source files and tests.json.')
        size=f.stat().st_size
        total+=size
        if size>512000 or total>16000000:raise ValueError('Project exceeds 512 KB per file or 16 MB total.')
        data[f.relative_to(base).as_posix()]=f.read_text(encoding='utf-8-sig')
    return data

def install_locked(root,pins,check):
    """Resolve only explicitly locked wheels. Never run package build hooks."""
    import subprocess,tempfile
    locked=[]
    for line in pins.splitlines():
        line=line.partition('#')[0].strip()
        if not line:continue
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,99}==[0-9][A-Za-z0-9.+_-]{0,59} +--hash=sha256:[0-9a-fA-F]{64}',line):
            raise ValueError('Lock every package and transitive dependency with name==version --hash=sha256:<digest>.')
        locked.append(line)
    if not 1<=len(locked)<=64:raise ValueError('Expected 1 to 64 pinned wheels.')
    check()
    with tempfile.TemporaryDirectory(prefix='Sakura-wheel-') as tmp:
        lock=Path(tmp)/'requirements.txt'
        lock.write_text('\n'.join(locked),encoding='ascii')
        env={k:os.environ[k] for k in ('SYSTEMROOT','TEMP','TMP','LOCALAPPDATA','USERPROFILE') if k in os.environ}
        env['PIP_CONFIG_FILE']=os.devnull
        argv=[sys.executable,'-I','-m','pip','--isolated','--disable-pip-version-check','--no-input','install',
              '--require-hashes','--only-binary=:all:','--ignore-installed','--no-compile','--index-url','https://pypi.org/simple',
              '--retries','1','--timeout','10','--target',str(Path(tmp)/'packages'),'-r',str(lock)]
        with subprocess.Popen(argv,cwd=tmp,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW) as proc:
            try:
                end=time.monotonic()+90
                while proc.poll() is None:
                    check()
                    if time.monotonic()>end:raise ValueError('Dependency installation timed out.')
                    time.sleep(.1)
            finally:
                if proc.poll() is None:proc.kill()
            if proc.returncode:raise ValueError('Wheel installation failed. Check hashes, transitive pins, platform and PyPI connectivity.')
        check()
        shutil.copytree(Path(tmp)/'packages',root/'deps',copy_function=shutil.copyfile)

def python_runtime(root,pins,check=lambda:None,install=False):
    runtime=Path(sys.executable).parent
    for f in runtime.iterdir():
        if f.suffix in ('.dll','.pyd','.zip') or f.name=='python.exe':shutil.copyfile(f,root/f.name)
    tag='python%d%d'%sys.version_info[:2]
    (root/(tag+'._pth')).write_text(tag+'.zip\n.\nsrc\ndeps\n')
    if install:
        install_locked(root,pins,check)
        return [root/'python.exe','-I','-S','-B']
    site=(runtime/'Lib/site-packages').resolve()
    size=0
    for pin in pins.splitlines():
        pin=pin.partition('#')[0].strip()
        if not pin:continue
        if not re.fullmatch(r'[\w-]+==[\w.+-]+',pin):raise ValueError('Use exact installed name==version dependencies.')
        name,version=pin.split('==')
        try:dist=importlib.metadata.distribution(name)
        except importlib.metadata.PackageNotFoundError:raise ValueError('Missing offline dependency '+pin)
        if dist.version!=version:raise ValueError('Offline dependency version unavailable: '+pin)
        for f in dist.files or []:
            if f.suffix not in ('.py','.json','.txt','.pyd','.dll') or '..' in f.parts or f.is_absolute() or ':' in str(f):continue
            src=Path(dist.locate_file(f)).resolve()
            if not src.is_relative_to(site) or not src.is_file():continue
            size+=src.stat().st_size
            if size>80000000:raise ValueError('Offline dependencies too large.')
            dest=root/'deps'/src.relative_to(site)
            dest.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(src,dest)
    return [root/'python.exe','-I','-S','-B']

def nuget_refs(root,pins,framework,check):
    """Restore locked library assemblies only. No MSBuild targets, scripts or global cache."""
    import hashlib,io,zipfile,requests
    lines=[line.strip() for line in pins.splitlines() if line.strip() and not line.lstrip().startswith('#')]
    if not 1<=len(lines)<=24:raise ValueError('Provide 1 to 24 locked NuGet packages.')
    budget=64000000
    deadline=time.monotonic()+65
    refs=[]
    versions=[framework]+['net%d.0'%v for v in range(int(framework[3:-2])-1,4,-1)]+['netstandard2.1','netstandard2.0']
    for line in lines:
        check()
        m=re.fullmatch(r'([A-Za-z0-9][A-Za-z0-9_.-]{0,99})==(\d+\.\d+\.\d+) --hash=sha256:([a-fA-F0-9]{64})',line)
        if not m:raise ValueError('Pin every NuGet library with Name==version --hash=sha256:<digest>.')
        name,version,digest=m.groups()
        url=f'https://api.nuget.org/v3-flatcontainer/{name}/{version}/{name}.{version}.nupkg'.lower()
        buf=io.BytesIO()
        with requests.get(url,stream=True,timeout=(5,10),allow_redirects=False) as response:
            if response.status_code!=200:raise ValueError('NuGet download unavailable for '+name)
            for chunk in response.iter_content(65536):
                check()
                budget-=len(chunk)
                if budget<0 or time.monotonic()>deadline:raise ValueError('NuGet download limit exceeded.')
                buf.write(chunk)
        if hashlib.sha256(buf.getvalue()).hexdigest()!=digest.lower():raise ValueError('NuGet hash mismatch for '+name)
        with zipfile.ZipFile(buf) as archive:
            for tfm in versions:
                libs=[i for i in archive.infolist() if re.fullmatch('lib/'+re.escape(tfm)+r'/[a-zA-Z0-9_][a-zA-Z0-9_.-]*\.dll',i.filename)]
                if libs:break
            if not libs:raise ValueError('No supported managed library in '+name)
            for item in libs:
                check()
                dest=root/Path(item.filename).name
                budget-=item.file_size
                if budget<0 or dest.is_reserved() or dest.exists() or dest.name.lower().startswith(('system.','microsoft.','app.','mscorlib.','netstandard.','coreclr.','hostfxr.','hostpolicy.')):
                    raise ValueError('Assembly conflict or size limit for '+dest.name)
                with dest.open('xb') as target:target.write(archive.read(item))
                refs.append('-r:'+str(dest))
    return refs

def latest(paths):
    paths=list(paths)
    if not paths:raise ValueError('Required desktop compiler or SDK missing.')
    return max(paths,key=lambda p:tuple(map(int,re.findall(r'\d+',p.name))))
def build(root,run,files,entry,check,install=False):
    ext=Path(entry).suffix
    pf=Path(os.environ['ProgramFiles'])
    x86=Path(os.environ['ProgramFiles(x86)'])
    if ext=='.py':return python_runtime(root,files.get('requirements.txt',''),check,install)+[entry],None
    if ext=='.cpp':
        vc=latest(p for folder in (pf,x86) for p in folder.glob('Microsoft Visual Studio/*/*/VC/Tools/MSVC/*') if (p/'bin/Hostx64/x64/cl.exe').is_file())
        kits=x86/'Windows Kits/10'
        sdk=latest(p for p in (kits/'Include').glob('10.*') if (p/'um').is_dir())
        lib=kits/'Lib'/sdk.name
        env={'INCLUDE':';'.join(map(str,[vc/'include',sdk/'ucrt',sdk/'shared',sdk/'um',root,root/'src'])),
             'LIB':';'.join(map(str,[vc/'lib/x64',lib/'ucrt/x64',lib/'um/x64']))}
        args=[vc/'bin/Hostx64/x64/cl.exe','/nologo','/EHsc','/std:c++20','/MT','/utf-8','/Fe:app.exe',*[k for k in files if k.endswith(('.cpp','.cc'))],'/link','/INCREMENTAL:NO']
        launch=[root/'app.exe']
    else:
        dot=pf/'dotnet'
        sdk=latest((dot/'sdk').glob('[0-9]*'))
        ref=latest((dot/'packs/Microsoft.NETCore.App.Ref').glob('[0-9]*'))
        framework='net'+ref.name.split('.')[0]+'.0'
        conf={'runtimeOptions':{'tfm':framework,'framework':{'name':'Microsoft.NETCore.App','version':ref.name}}}
        (root/'app.runtimeconfig.json').write_text(json.dumps(conf))
        references=['-r:'+str(p) for p in (ref/'ref'/framework).glob('*.dll')]
        if install:references.extend(nuget_refs(root,files.get('nuget-lock.txt',''),framework,check))
        (root/'refs.rsp').write_text('\n'.join('"-r:'+r[3:]+'"' for r in references))
        args=[dot/'dotnet.exe',sdk/'Roslyn/bincore/csc.dll','-nologo','-noconfig','-nostdlib','-out:app.dll','@refs.rsp',*[k for k in files if k.endswith('.cs')]]
        launch=[dot/'dotnet.exe',root/'app.dll']
        env={'DOTNET_PROCESSOR_COUNT':'2','DOTNET_NOLOGO':'1'}
    status,out,err=run(args,extra=env,build=True,timeout=25,check=check)
    return launch,((err or out or str(status))[:700] if status else None)

def test(files,entry,tests,check=lambda:None,install=False):
    failures=[]
    with workspace() as (root,run):
        for name,code in files.items():
            path=root/name
            if not path.resolve().is_relative_to(root) or path.suffix not in ('.py','.h','.hpp','.cc','.cpp','.cs','.txt'):raise ValueError('Unexpected source.')
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(code,encoding='utf8')
        launch,error=build(root,run,files,entry,check,install)
        if error:return dict(count=len(tests),failed=len(tests),errors=[dict(i=0,error=error)])
        start=time.monotonic()
        for i,t in enumerate(tests):
            check()
            if time.monotonic()-start>30:raise ValueError('Suite timed out.')
            status,out,err=run(launch,input=t['stdin'],check=check)
            if status or out.replace('\r\n','\n')!=t['stdout'].strip().replace('\r\n','\n'):
                failures.append(dict(i=i,input=t['stdin'][:260],expected=t['stdout'][:260],actual=out[:260],error=err[-420:] or status))
    return dict(count=len(tests),failed=len(failures),errors=failures[:4])
