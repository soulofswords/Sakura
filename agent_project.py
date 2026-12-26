import hashlib,json,os,re,shutil,subprocess,tempfile,time,uuid
from pathlib import Path

def snapshot(root,name):
    if not re.fullmatch(r'[\w-]{1,60}',name):raise ValueError('Invalid project name.')
    data={}
    base=root/name
    if base.resolve()!=base:raise ValueError('Linked project directory.')
    import agent_native
    native=agent_native.snapshot(base)
    if native:return native
    entries=[s for s in ('index.js','index.ts','src/index.js','src/index.ts') if (base/s).is_file()]
    if len(entries)>1:raise ValueError('Ambiguous project entry point.')
    queue=['tests.json',*(entries or ['index.js'])]
    for file in queue:
        if file in data:continue
        if len(data)>=512:raise ValueError('Too many imported modules.')
        p=root/name/file
        if p.resolve()!=p or (p.exists() and (not p.is_file() or p.stat().st_size>24000)):raise ValueError('Use small files without links.')
        data[file]=p.read_text(encoding='utf-8-sig') if p.exists() else ''
        if file=='tests.json':continue
        for spec in re.findall(r"""(?:\bfrom\s*|\brequire\s*\(\s*|\bimport\s*)['"](\.{1,2}/[\w./-]+)['"]""",data[file]):
            dep=Path(os.path.abspath(p.parent/spec))
            if not dep.is_relative_to(base) or any(s.startswith('.') or s=='node_modules' for s in dep.relative_to(base).parts):
                raise ValueError('Import outside project source.')
            candidates=[dep] if dep.suffix in ('.ts','.js') else [Path(str(dep)+s) for s in ('.ts','.js','/index.ts','/index.js')]
            if dep.suffix=='.js' and not dep.exists():candidates=[dep.with_suffix('.ts')]
            matches=[f for f in candidates if f.is_file()]
            if len(matches)!=1:raise ValueError('Missing or ambiguous local module '+spec)
            queue.append(matches[0].relative_to(base).as_posix())
    return data

def digest(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()

def js_notes(code):
    notes=[]
    if re.search(r'\\[wW]',code):
        notes.append(r'JavaScript \w includes underscore and \W excludes underscore. For precise sets use explicit character ranges with the appropriate repetition quantifier.')
    if re.search(r'\.trim\(\s*[^)\s]',code):
        notes.append('String.trim ignores its arguments and removes whitespace only.')
    if '.sort()' in code:
        notes.append('Array.sort without a comparator compares strings, even for numbers.')
    return notes

def plan(goal,workspace):
    m=re.search(r'(?i)\bproject\s+([\w-]{1,60})\b',goal)
    if not m or not re.search(r'(?i)\b(?:debug|repair|fix|implement|build|write|create|test|run)\b',goal):return
    root=Path(workspace).resolve()
    data=snapshot(root,m[1])
    if not data['tests.json'] and ((root/m[1]).exists() or re.search(r'(?i)\b(?:debug|repair|fix)\b',goal)):
        raise ValueError('Expected tests.json in the project.')
    return dict(operation='project',name=m[1],digest=digest(data))

def suite(raw):
    tests=json.loads(raw)
    if isinstance(tests,list) and 1<=len(tests)<=32 and all(isinstance(t,dict) and set(t)=={'stdin','stdout'} and all(isinstance(v,str) for v in t.values()) for t in tests):
        return tests
    if not isinstance(tests,list) or not 1<=len(tests)<=32 or any(not isinstance(t,dict) or set(t)!={'args','expected'} or not isinstance(t['args'],list) for t in tests):
        raise ValueError('Tests require an array of {args: [...], expected: value}.')
    json.dumps(tests,allow_nan=False)
    return tests

def preserve_calls(old,new):
    import ast
    imported={a.asname or a.name.split('.')[0] for n in ast.walk(old)
              if isinstance(n,(ast.ImportFrom,ast.Import)) for a in n.names}
    def calls(tree):
        return {ast.unparse(n.func).split('.')[0] for n in ast.walk(tree) if isinstance(n,ast.Call)}
    if (calls(old)&imported)-calls(new):
        raise ValueError('Keep existing calls to imported functions. Repair their definitions instead.')

def relevant(files,entry,goal,errors,attempts):
    """Rank complete modules by diagnostic references, requested symbols and imports."""
    if len(files)<=10 and sum(map(len,files.values()))<=12000:return files
    diagnostics=str(errors).casefold()
    tokens=lambda s:set(re.findall(r'[a-zA-Z_]\w{2,}',s.casefold()))
    terms=tokens(goal)-tokens('use desktop project run test tests debug code repair module')
    references=tokens(files[entry])
    direct=set()
    if entry.endswith('.cs'):
        classes=set(re.findall(r'\b(\w+)\s*\.\s*\w+\s*\(',files[entry]))
        direct.update(k for k in files if Path(k).stem in classes)
    if entry.endswith('.py'):
        import ast
        try:
            tree=ast.parse(files[entry])
            calls={ast.unparse(n.func).split('.')[0] for n in ast.walk(tree) if isinstance(n,ast.Call)}
            for n in ast.walk(tree):
                if isinstance(n,ast.ImportFrom) and n.module and any((a.asname or a.name) in calls for a in n.names):
                    direct.add(n.module.replace('.','/')+'.py')
        except SyntaxError:pass
    recent={a['file'] for a in attempts[-2:]}
    def score(name):
        stem=Path(name).stem.casefold()
        return (1000*(name.casefold() in diagnostics)+500*(name in direct)+100*(stem in terms)+50*(stem in references)
                +20*len(terms & tokens(files[name][:12000]))-10*(name in recent))
    result={}
    remaining=12000
    for k in dict.fromkeys([entry,*sorted(files,key=score,reverse=True)]):
        if k in ('requirements.txt','nuget-lock.txt'):continue
        if k.endswith('.cs') and direct and k!=entry and k not in direct and k.casefold() not in diagnostics and '(' not in files[k]:continue
        if entry.endswith('.py') and direct and k!=entry and k not in direct and k.casefold() not in diagnostics and not re.search(r'(?m)^\s*(?:class|def|async def)\s',files[k]):continue
        if len(files[k])>remaining:continue
        result[k]=files[k]
        remaining-=len(files[k])
        if len(result)>=10:break
    if not result:raise ValueError('No complete module fits the repair context.')
    return result

def execute(task,run,model,check,actions):
    from agent_goal import ask,pick_app,TEXT
    from agent_desktop_workflow import installed
    root=Path(run['workspace']).resolve()
    data=snapshot(root,task['name'])
    if digest(data)!=task['digest']:raise ValueError('Project inputs changed.')
    goal=run['goal']
    check()
    if not data['tests.json']:
        data['tests.json']=ask(model,'Design three acceptance tests for the function. Return tests as JSON text containing an array of objects with args (array of positional arguments) and expected (JSON return value). No code fences.',dict(request=goal),{'tests':TEXT})['tests']
    tests=suite(data['tests.json'])
    check()
    import agent_native
    language=agent_native.EXT.get(Path(next(iter(data))).suffix)
    install=task.get('install',False)
    if install and (not data.get({'Python':'requirements.txt','C#':'nuget-lock.txt'}.get(language)) or any(k.casefold().startswith('deps/') for k in data)):
        raise ValueError('Provide locked Python requirements.txt or C# nuget-lock.txt and no deps directory.')
    if bool(language)!=('stdin' in tests[0]):raise ValueError('Use stdin and stdout strings for console tests, args and expected for JS/TS.')
    excluded=[]
    for _ in range(4):
        check()
        name,exe=pick_app(model,'graphical '+(language or 'JavaScript')+' editor with a JavaScript extension development host',excluded=tuple(excluded))
        base=Path(exe).parent
        if any((f.parent/'out'/'vs').is_dir() for pat in ('resources/app/product.json','*/resources/app/product.json') for f in base.glob(pat)):break
        excluded.append(name)
        actions.append(['Incompatible extension host',name])
    else:raise ValueError('No compatible extension host found.')
    project=root/(task['name']+'-'+uuid.uuid4().hex[:8])
    project.mkdir()
    files={k:v for k,v in data.items() if k!='tests.json'}
    entry=next(iter(files))
    path=project/entry
    for file,content in data.items():
        (project/file).parent.mkdir(parents=True,exist_ok=True)
        with (project/file).open('xb') as f:f.write(content.encode())
    if not language:(project/'package.json').write_text(json.dumps(dict(private=True,type='commonjs',main=entry)),encoding='utf8')
    code=files[entry]
    multi=len(files)>1 or entry!='index.js'
    errors=[]
    best=None
    baseline=None
    attempts=[]
    with tempfile.TemporaryDirectory(prefix='Sakura-project-',ignore_cleanup_errors=True) as folder:
        ext=Path(folder)
        manifest=dict(name='sakura-project-tests',publisher='sakura',version='1.0.0',engines={'vscode':'^1.80.0'},main='./index.cjs',activationEvents=['*'])
        (ext/'package.json').write_text(json.dumps(manifest),encoding='utf8')
        shutil.copyfile(Path(__file__).with_name('sakura-project.cjs'),ext/'index.cjs')
        (ext/'config.json').write_text(json.dumps(dict(root=str(project),entry=entry,tests=tests,files=files,native=bool(language))),encoding='utf8')
        check()
        if installed(name)!=exe:raise ValueError('Application changed.')
        subprocess.Popen([exe,'--new-window','--extensionDevelopmentPath='+folder,str(path)],cwd=base,shell=False)
        actions.append([name,project.name])
        for i in range(7 if multi else 4):
            check()
            target=entry
            if multi and (i or not code.strip()):
                current=files
                if language and baseline and len(errors)>baseline[0] and len([k for k in files if files[k]!=baseline[1][k]])==1:
                    current=baseline[1]
                    errors=baseline[2]
                context=relevant(current,entry,goal,errors,attempts)
                editable=[k for k in context if k not in ('requirements.txt','nuget-lock.txt')]
                if language and len(files)>32 and entry in editable and len(editable)>1 and entry not in str(errors):
                    editable.remove(entry)
                    context={k:v for k,v in context.items() if k!=entry}
                rules=('Language: '+language+'. Preserve stdin and stdout protocol, headers, dependencies and file names. Use only standard libraries and existing dependencies. No network, process or filesystem operations.' if language else 'No external modules or I/O.')
                fields={'file':{'type':'string','enum':editable},'diagnosis':TEXT,'code':TEXT}
                instruction='Return the entire replacement file.'
                if language:
                    if i>=3:
                        instruction+=' Use a simple brute-force reference algorithm with standard collections. Enumerate individual elements explicitly and derive the answer from the resulting collection. Avoid incremental arithmetic if previous attempts failed. No comments.'
                    else:
                        instruction+=' Keep all unaffected lines unchanged. Trace a failure briefly, check boundary conditions, make one minimal correction and preserve any prior improvements. No added comments.'
                payload=dict(goal=goal,entry=entry,sources=context,failures=errors,tests=tests[:6],prior=attempts[-2:])
                if language=='Python':
                    fields.pop('diagnosis')
                    instruction='Return the entire corrected Python file. Focus on the simplest failing case. Keep unchanged lines, make a minimal fix. Do not include comments or explanations.'
                    payload=dict(goal=goal,sources=context,failures=sorted(errors,key=lambda e:len(e.get('input','')))[:2])
                prompt='Repair one source module. Choose the file containing the defect, preserve imports, exports, types and module responsibilities. Never bypass dependencies, change tests or hardcode examples. '+rules+' '+instruction
                for retry in range(3):
                    if language=='Python' and retry:
                        candidate=next((k for k in editable if k!=entry and re.search(r'(?m)^def\s',context[k])),editable[0])
                        repair=ask(model,'Debug the following Python module in isolation. Use a different algorithm. Rewrite comprehensions as explicit for loops. Separate per-element calculations from operations performed once before or after the loop. Check inclusive and exclusive comparisons. Explain the bug in one sentence then write the corrected function including its def line. Keep arguments unchanged. No imports, hardcoded tests or I/O.',
                            dict(request=goal,module=candidate,source=context[candidate],observations=payload['failures']),{'bug':TEXT,'code':TEXT})
                        proposed=dict(file=candidate,code=repair['code'])
                    else:
                        proposed=ask(model,prompt,payload,fields)
                    target=proposed['file']
                    if target not in editable:raise ValueError('Unknown module.')
                    try:
                        code=re.sub(r'^\x60{3}[\w+#-]*\s*|\s*\x60{3}$','',proposed['code'].strip())+'\n'
                        if language=='C#':
                            imports=re.findall(r'(?m)^using [\w.]+;',current[target])
                            code=''.join(line+'\n' for line in imports if line not in code)+code
                            if '...' in code and '...' not in current[target]:
                                raise ValueError('Return complete code, no placeholders.')
                            declarations=lambda source:set(re.findall(r'\b(?:class|struct|interface|enum|record)\s+(\w+)',source))
                            added=declarations(code)-declarations(files[target])
                            if added and any(added & declarations(v) for k,v in files.items() if k!=target):
                                raise ValueError('Duplicate type from another module.')
                        if language=='Python':
                            import ast
                            try:
                                old=ast.parse(current[target])
                                new=ast.parse(code)
                                if retry and len(new.body)==1 and isinstance(new.body[0],ast.FunctionDef):
                                    matches=[n for n in old.body if isinstance(n,ast.FunctionDef) and n.name==new.body[0].name]
                                    if len(matches)!=1:raise ValueError('Unknown function.')
                                    fn=matches[0]
                                    lines=current[target].splitlines(keepends=True)
                                    code=''.join(lines[:fn.lineno-1])+code+''.join(lines[fn.end_lineno:])
                                preserve_calls(old,ast.parse(code))
                                if ast.dump(ast.parse(code))==ast.dump(ast.parse(files[target])):
                                    raise ValueError('No functional change to '+target)
                            except SyntaxError:
                                try:ast.parse(code)
                                except SyntaxError as exc:raise ValueError(str(exc)) from exc
                        if language and code==files[target]:raise ValueError('Unchanged file.')
                        break
                    except ValueError as exc:
                        if retry==2:raise
                        if language and len(editable)>1:
                            editable.remove(target)
                            fields['file']={'type':'string','enum':editable}
                        payload['edit_error']=str(exc)+' Choose another module or a different algorithm.'
                if not 1<len(code.encode())<=24000:raise ValueError('Invalid source length.')
            elif i or not code.strip():
                strategy=['Implement from the specification.', 'Trace the first failure and identify the incorrect operation.',
                          'Discard the previous implementation. Use an explicit loop with state instead of a chained expression or regex.',
                          'Use a different algorithm with intermediate arrays. Check boundary cases by hand.'][i]
                if best:
                    failed,code,errors=best
                    if failed<len(tests):
                        strategy='Preserve passing cases. Make a minimal correction to the best solution. Check the exact JavaScript semantics of character classes, operators and built-in methods.'
                if i>=2:
                    strategy='Compare the previous attempts and combine the parts that passed. Preserve necessary quantifiers and boundary checks. Avoid shorthand classes. Never repeat a failing implementation.'
                proposed=ask(model,'Implement or repair the complete JavaScript index.js. Use module.exports = function(...) { ... }; Return a JSON-compatible result. No printing, dependencies or I/O. Generalize beyond examples. Never change tests. '+strategy+' Explain the logic briefly in diagnosis before writing code.',
                    dict(request=goal,current=code[:3000],tests=tests[:8],failures=errors,previous=attempts[-2:],runtime_notes=js_notes(code)),{'diagnosis':TEXT,'code':TEXT})
                code=re.sub(r'^\x60{3}(?:javascript|js)?\s*|\s*\x60{3}$','',proposed['code'].strip())+'\n'
                if not 1<len(code)<24000:raise ValueError('Invalid source length.')
            check()
            files[target]=code
            (ext/'pending').write_bytes(json.dumps(dict(file=target,source=code)).encode())
            (ext/'pending').rename(ext/('edit'+str(i)))
            receipt=ext/(str(i)+'.json')
            until=time.monotonic()+40
            while not receipt.exists():
                check()
                ready=ext/('saved'+str(i))
                if language and ready.exists() and not (ext/('results'+str(i))).exists():
                    if any((project/k).read_text(encoding='utf8')!=v for k,v in files.items()):raise ValueError('Source changed.')
                    outcome=agent_native.test(files,entry,tests,check,install=install)
                    if install:actions.append(['Installed locked '+language+' libraries in temporary environment'])
                    (ext/'temp-result').write_text(json.dumps(outcome),encoding='utf8')
                    (ext/'temp-result').rename(ext/('results'+str(i)))
                    until=time.monotonic()+12
                if time.monotonic()>until:raise ValueError('Timed out waiting for editor tests.')
                time.sleep(.2)
            result=json.loads(receipt.read_text(encoding='utf8'))
            if 'error' in result:raise ValueError(result['error'])
            if any((project/k).read_text(encoding='utf8')!=v for k,v in files.items()) or result['count']!=len(tests) or suite((project/'tests.json').read_text(encoding='utf8'))!=tests:
                raise ValueError('Output or tests changed.')
            errors=result['errors']
            attempts.append(dict(file=target,source=code[:1200],failed=[e['i'] for e in errors]))
            if multi:actions.append(['Module',target])
            if not best or result['failed']<best[0]:
                best=result['failed'],code,errors
                baseline=result['failed'],files.copy(),errors
            actions.append(['Tests',i+1,result['count'],result['failed'],str(errors)[:220]])
            if not result['failed']:
                return f"{name} · {project.name} · {len(tests)}/{len(tests)} tests passed after {i+1} run(s). Original unchanged."
    raise ValueError('Tests still failing in '+project.name+': '+str(errors)[:250])
