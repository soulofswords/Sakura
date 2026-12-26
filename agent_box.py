"""Disposable Windows AppContainer per build, no capability grants or host shell."""
import ctypes as c,os,sys,tempfile,uuid,subprocess,time,contextlib
from pathlib import Path
from ctypes import wintypes as w

class Startup(c.Structure):
    _fields_=[('cb',w.DWORD),('reserved',w.LPWSTR),('desktop',w.LPWSTR),('title',w.LPWSTR),
              ('fields',w.DWORD*8),('show',w.WORD),('n',w.WORD),('data',c.c_void_p),
              ('stdin',w.HANDLE),('stdout',w.HANDLE),('stderr',w.HANDLE),('attrs',c.c_void_p)]
class Info(c.Structure):
    _fields_=[('process',w.HANDLE),('thread',w.HANDLE),('pid',w.DWORD),('tid',w.DWORD)]
class Caps(c.Structure):
    _fields_=[('sid',c.c_void_p),('caps',c.c_void_p),('count',w.DWORD),('reserved',w.DWORD)]

@contextlib.contextmanager
def workspace():
    if sys.platform!='win32':raise ValueError('Windows AppContainer required for compiled tasks.')
    dll=Path(sys.executable).parent/'Lib/site-packages/pywin32_system32'
    with os.add_dll_directory(str(dll)) if dll.is_dir() else contextlib.nullcontext():
        import win32job,win32security
    sid=c.c_void_p()
    profile='Sakura.Task.'+uuid.uuid4().hex
    api=c.WinDLL('userenv')
    if api.CreateAppContainerProfile(profile,profile,profile,None,0,c.byref(sid)):
        raise ValueError('Could not create isolated task profile.')
    try:
        with tempfile.TemporaryDirectory(prefix='sakura-run-') as temp:
            root=Path(temp).resolve()
            text=w.LPWSTR()
            adv=c.WinDLL('advapi32')
            if not adv.ConvertSidToStringSidW(sid,c.byref(text)):raise c.WinError()
            try:
                acl=Path(os.environ['SystemRoot'])/'System32/icacls.exe'
                subprocess.run([str(acl),str(root),'/grant','*'+text.value+':(OI)(CI)M','/setintegritylevel','(OI)(CI)L'],check=True,capture_output=True,creationflags=0x08000000)
            finally:c.windll.kernel32.LocalFree(text)
            yield root,lambda args,**opts:_run(root,sid,args,**opts)
    finally:
        c.windll.advapi32.FreeSid(sid)
        api.DeleteAppContainerProfile(profile)

def _run(root,sid,args,*,input='',extra=None,timeout=6,build=False,check=lambda:None):
    import msvcrt,win32job
    k=c.WinDLL('kernel32',use_last_error=True)
    def ok(result):
        if not result:raise c.WinError(c.get_last_error())
    job=win32job.CreateJobObject(None,uuid.uuid4().hex)
    limits=win32job.QueryInformationJobObject(job,9)
    limits['BasicLimitInformation'].update(LimitFlags=0x2000|0x200|8,ActiveProcessLimit=8 if build else 1)
    limits['JobMemoryLimit']=1024*1024*768
    win32job.SetInformationJobObject(job,9,limits)
    env=dict(LOCALAPPDATA=os.environ['LOCALAPPDATA'],USERPROFILE=os.environ['USERPROFILE'],APPDATA=os.environ['APPDATA'],SystemRoot=os.environ['SystemRoot'],TEMP=str(root),TMP=str(root),PATH=os.environ['SystemRoot']+'\\System32',DOTNET_EnableDiagnostics='0',**(extra or {}))
    block=c.create_unicode_buffer(''.join(key+'='+val+'\0' for key,val in sorted(env.items())))
    with tempfile.TemporaryFile() as src,tempfile.TemporaryFile() as dst,tempfile.TemporaryFile() as err:
        src.write(input.encode());src.seek(0)
        handles=(w.HANDLE*3)(*(msvcrt.get_osfhandle(f.fileno()) for f in (src,dst,err)))
        size=c.c_size_t()
        k.InitializeProcThreadAttributeList(None,2,0,c.byref(size))
        attrs=c.create_string_buffer(size.value)
        ok(k.InitializeProcThreadAttributeList(attrs,2,0,c.byref(size)))
        pi=Info()
        try:
            caps=Caps(sid)
            for key,obj in [(0x20009,caps),(0x20002,handles)]:
                ok(k.UpdateProcThreadAttribute(attrs,0,key,c.byref(obj),c.sizeof(obj),None,None))
            si=Startup(cb=c.sizeof(Startup),attrs=c.addressof(attrs))
            si.fields[7]=0x100
            si.stdin,si.stdout,si.stderr=handles
            cmd=c.create_unicode_buffer(subprocess.list2cmdline(list(map(str,args))))
            check()
            try:
                for h in handles:os.set_handle_inheritable(h,True)
                ok(k.CreateProcessW(str(args[0]),cmd,None,None,True,0x08080404,block,str(root),c.byref(si),c.byref(pi)))
            finally:
                for h in handles:os.set_handle_inheritable(h,False)
            ph=w.HANDLE(pi.process)
            ok(k.AssignProcessToJobObject(w.HANDLE(int(job)),ph))
            if k.ResumeThread(w.HANDLE(pi.thread))==-1:raise c.WinError(c.get_last_error())
            end=time.monotonic()+timeout
            while k.WaitForSingleObject(ph,75)==258:
                check()
                if time.monotonic()>end or any(os.fstat(f.fileno()).st_size>262144 for f in (dst,err)):
                    raise ValueError('Isolated task hit a runtime or output limit.')
            status=w.DWORD()
            ok(k.GetExitCodeProcess(ph,c.byref(status)))
            dst.seek(0);err.seek(0)
            return status.value,dst.read(65536).decode('utf8','replace').strip(),err.read(4096).decode('utf8','replace').strip()
        finally:
            k.DeleteProcThreadAttributeList(attrs)
            if pi.process:
                k.TerminateProcess(w.HANDLE(pi.process),1)
                k.CloseHandle(w.HANDLE(pi.thread));k.CloseHandle(w.HANDLE(pi.process))
            job.Close()
