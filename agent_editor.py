"""Editor-hosted JavaScript for bounded, numeric desktop tasks."""
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import uuid

# Generate JavaScript exclusively from numeric syntax. No model text, identifiers,
# property lookups, imports, calls to host APIs or dynamic strings cross the boundary.
def compile_js(source):
    if len(source)>1800:
        raise ValueError('Too long')
    tree=ast.parse(source)
    if len(list(ast.walk(tree)))>180:
        raise ValueError('Too complex')
    names={}
    lines=[]
    ops={ast.Add:'+',ast.Sub:'-',ast.Mult:'*',ast.Div:'/',ast.Mod:'%',ast.Eq:'===',
         ast.NotEq:'!==',ast.Lt:'<',ast.Gt:'>',ast.LtE:'<=',ast.GtE:'>='}
    def emit(n,local=None):
        if isinstance(n,ast.Constant) and type(n.value) in (float,int) and abs(n.value)<=1e6:
            return str(n.value),False
        if isinstance(n,ast.Name):
            if n.id==local:return 'x',False
            if n.id in names:return names[n.id]
        if isinstance(n,ast.UnaryOp) and isinstance(n.op,ast.USub):
            return '(-'+scalar(n.operand,local)+')',False
        if isinstance(n,ast.BinOp) and isinstance(n.op,ast.Pow) and isinstance(n.right,ast.Constant) and type(n.right.value)==int and 0<=n.right.value<=8:
            return 'Math.pow('+scalar(n.left,local)+', '+str(n.right.value)+')',False
        if isinstance(n,ast.BinOp) and type(n.op) in ops:
            return '('+scalar(n.left,local)+' '+ops[type(n.op)]+' '+scalar(n.right,local)+')',False
        if isinstance(n,ast.Compare) and len(n.ops)==1 and type(n.ops[0]) in ops:
            return '('+scalar(n.left,local)+' '+ops[type(n.ops[0])]+' '+scalar(n.comparators[0],local)+')',False
        if isinstance(n,(ast.List,ast.Tuple)) and n.elts:
            return '['+', '.join(scalar(i,local) for i in n.elts)+']',True
        if isinstance(n,(ast.ListComp,ast.GeneratorExp)) and len(n.generators)==1 and local is None:
            gen=n.generators[0]
            if not isinstance(gen.target,ast.Name) or gen.is_async:raise ValueError('Expected one loop variable')
            seq,is_array=emit(gen.iter)
            if not is_array:raise ValueError('Expected array')
            for test in gen.ifs:seq+='.filter(x => '+scalar(test,gen.target.id)+')'
            return seq+'.map(x => '+scalar(n.elt,gen.target.id)+')',True
        if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and not n.keywords and n.args:
            fn=n.func.id
            arg,seq=emit(n.args[0] if len(n.args)==1 else ast.List(elts=n.args),local)
            if seq and fn in ('max','min'):return 'Math.'+fn+'(...'+arg+')',False
            if seq and fn=='sum':return arg+'.reduce((a, b) => a + b, 0)',False
            if seq and fn=='len':return arg+'.length',False
            if not seq and fn=='abs':return 'Math.abs('+arg+')',False
        raise ValueError('Unsupported numeric expression')
    def scalar(n,local=None):
        value,array=emit(n,local)
        if array:raise ValueError('Expected scalar')
        return value
    for stmt in tree.body:
        if isinstance(stmt,ast.Assign) and len(stmt.targets)==1 and isinstance(stmt.targets[0],ast.Name):
            value,array=emit(stmt.value)
            key='v'+str(len(lines))
            names[stmt.targets[0].id]=(key,array)
            lines.append('const '+key+' = '+value+';')
        elif isinstance(stmt,ast.Expr) and isinstance(stmt.value,ast.Call) and isinstance(stmt.value.func,ast.Name) and stmt.value.func.id=='print' and len(stmt.value.args)==1 and not stmt.value.keywords:
            lines.append('console.log('+scalar(stmt.value.args[0])+');')
        else:raise ValueError('Use assignments and print only')
    if not any(s.startswith('console.log') for s in lines):raise ValueError('Print the answer')
    return '\n'.join(lines)+'\n'

HOST=r"""
const api = require('vscode');
const fs = require('fs');
const crypto = require('crypto');
const vm = require('vm');
exports.activate = async function(ctx) {
    const cfg = require('./task.json');
    const reply = data => fs.writeFileSync(ctx.extensionPath+'/receipt.json',JSON.stringify(data),{flag:'wx'});
    try {
        const doc = await api.workspace.openTextDocument(api.Uri.file(cfg.path));
        await api.window.showTextDocument(doc,{preview:false});
        const source=doc.getText().replace(/\r\n/g,'\n');
        if(doc.isDirty || crypto.createHash('sha256').update(source).digest('hex')!==cfg.hash)
            throw Error('Editor source changed');
        const out = api.window.createOutputChannel('Sakura results');
        ctx.subscriptions.push(out);
        const body = "'use strict';const results=[];const console={log:n=>results.push(n)};\n"+source+"\nJSON.stringify(results)";
        const values=JSON.parse(vm.runInNewContext(body,Object.create(null),{
            timeout:500,contextCodeGeneration:{strings:false,wasm:false}}));
        if(!values.length || !values.every(Number.isFinite))throw Error('Expected finite numeric results');
        const stdout=values.join('\n');
        out.appendLine(doc.fileName.split(/[\\/]/).pop()+'\n'+stdout);
        out.appendLine('RESULTS = '+values.join(' | '));
        out.show(false);
        await new Promise(resolve=>setTimeout(resolve,600));
        reply({hash:cfg.hash,stdout});
    } catch(e) {reply({error:String(e).slice(0,200)});}
};
"""

def run_editor(model,goal,root,check,actions):
    from agent_goal import ask,pick_app,TEXT
    import agent_desktop_workflow as d
    import psutil
    error=''
    for attempt in range(3):
        check()
        plan=ask(model,'Write executable Python for the requested numerical task. Use only numeric list literals, assignments, basic arithmetic, simple list comprehensions, sum, min, max, abs, len. Print numbers only with print(). No strings, indexing, imports, comments, power operator or loops. Include only source code.',
                 dict(request=goal,previous_error=error),{'code':TEXT})
        try:
            source=compile_js(plan['code'].strip())
            break
        except (ValueError,SyntaxError) as exc:error=str(exc)+' Revise this Python: '+plan['code'][:300]
    else:raise ValueError(error)
    check()
    name,exe=pick_app(model,'graphical JavaScript source editor supporting an extension development host')
    base=Path(exe).parent
    if not any((f.parent/'out'/'vs').is_dir() for pat in ('resources/app/product.json','*/resources/app/product.json') for f in base.glob(pat)):
        raise ValueError('Selected editor lacks the supported extension host.')
    check()
    path=root/('Result-'+uuid.uuid4().hex[:10]+'.js')
    with path.open('xb') as f:f.write(source.encode())
    digest=hashlib.sha256(source.encode()).hexdigest()
    manifest=dict(name='sakura-local-calculation',publisher='sakura',version='1.0.0',engines={'vscode':'^1.80.0'},main='./index.js',activationEvents=['*'])
    with tempfile.TemporaryDirectory(prefix='Sakura-editor-',ignore_cleanup_errors=True) as tmp:
        ext=Path(tmp)
        (ext/'package.json').write_text(json.dumps(manifest),encoding='utf8')
        (ext/'index.js').write_text(HOST,encoding='utf8')
        (ext/'task.json').write_text(json.dumps(dict(path=str(path),hash=digest)),encoding='utf8')
        check()
        if d.installed(name)!=exe:raise ValueError('Editor changed.')
        subprocess.Popen([exe,'--new-window','--extensionDevelopmentPath='+tmp,str(path)],cwd=base,shell=False)
        actions.append([name,path.name])
        deadline=time.monotonic()+35
        receipt=ext/'receipt.json'
        while time.monotonic()<deadline:
            check()
            time.sleep(.35)
            if not receipt.exists():continue
            try:result=json.loads(receipt.read_text(encoding='utf8'))
            except json.JSONDecodeError:continue
            if result.get('hash')!=digest:raise ValueError(result.get('error','Unverified editor result.'))
            windows=[r for r in d.ui.windows() if path.name in r['title'] and Path(psutil.Process(d.identity(r)[2]).exe())==Path(exe)]
            if len(windows)==1:break
        else:raise ValueError('No verified output from the editor extension host.')
        bound=d.identity(windows[0])
        d.ui._focus(bound[0])
        time.sleep(1)
        check()
        row=d.check_window(bound)
        if not row['focused']:raise ValueError('Editor lost focus.')
        output=result['stdout']
        fields={'records':TEXT}
        for attempt in range(3):
            check()
            row=d.check_window(bound)
            if not row['focused']:raise ValueError('Editor lost focus.')
            try:
                seen=d.vision(model,row,dict(panel='Sakura results'),
                    'Locate the line starting RESULTS = in the Output panel. Return only the numbers AFTER the equals sign separated by |, no source code.',fields)
                recognized='\n'.join(re.split(r'[|,\s]+',seen['records'].split('=')[-1].strip()))
            except (json.JSONDecodeError,AttributeError):
                recognized=''
            if recognized==output:break
            time.sleep(.8)
        actions.append(['Editor output',output,recognized[:100]])
        if recognized!=output:raise ValueError('Editor ran but the screen output could not be confirmed.')
        return name+' executed '+path.name+' in its extension host. Verified visible output:\n'+output
