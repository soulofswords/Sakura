"""User-authored reusable procedures. Procedures never grant execution approval."""
import json
import re
import threading
from pathlib import Path
from atomic_state import state_lock,atomic_text

class AgentSkills:
    def __init__(self, path):
        self.path=Path(path); self.lock=threading.RLock()
    def list(self):
        with self.lock:
            try:
                if self.path.stat().st_size > 1024 * 1024:
                    return []
                data=json.loads(self.path.read_text(encoding='utf-8'))
                if not isinstance(data, list) or len(data) > 50:
                    return []
                result = []
                names = set()
                for item in data:
                    if not isinstance(item, dict):
                        continue
                    name, instructions = item.get('name'), item.get('instructions')
                    if (not isinstance(name, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,59}', name)
                            or name in names or not isinstance(instructions, str)
                            or not 10 <= len(instructions.strip()) <= 4000):
                        continue
                    fields = ('description', 'source')
                    if any(not isinstance(item.get(key, ''), str) or len(item.get(key, '')) > 600 for key in fields):
                        continue
                    lists = ('required_tools', 'dependencies')
                    if any(not isinstance(item.get(key, []), list) or len(item.get(key, [])) > 30
                           or any(not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,120}', value)
                                  for value in item.get(key, [])) for key in lists):
                        continue
                    clean = {key: item[key] for key in ('name', 'instructions', *fields, *lists) if key in item}
                    provenance = item.get('provenance')
                    if isinstance(provenance, dict):
                        clean['provenance'] = {key: provenance[key] for key in ('label', 'sha256')
                                               if isinstance(provenance.get(key), str) and len(provenance[key]) <= 250}
                    if 'script_execution' in item:
                        clean['script_execution'] = False
                    names.add(name)
                    result.append(clean)
                return result
            except (OSError, ValueError, RecursionError):
                return []
    def _write(self, items):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        atomic_text(self.path,json.dumps(items,ensure_ascii=False))
    @staticmethod
    def _validate(name,instructions):
        if not isinstance(name,str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,59}',name):
            raise ValueError('Use a skill name of up to 60 lowercase letters, numbers or hyphens.')
        if not isinstance(instructions,str) or not 10<=len(instructions.strip())<=4000:
            raise ValueError('Write a procedure of 10 to 4000 characters.')
    def save(self, name, instructions):
        self._validate(name,instructions)
        with self.lock,state_lock(self.path):
            items=self.list()
            if any(item['name']==name for item in items):raise ValueError('That skill already exists. Delete it first or choose another name.')
            if len(items)>=50:raise ValueError('The skills library is full (50 skills).')
            item={'name':name,'instructions':instructions.strip(),'source':'user-provided'}
            self._write(items+[item]);return item
    def update(self, name, instructions):
        self._validate(name,instructions)
        with self.lock,state_lock(self.path):
            items=self.list()
            item=next((x for x in items if x['name']==name),None)
            if item is None:raise ValueError('Skill not found. Choose an existing skill.')
            item['instructions']=instructions.strip()
            self._write(items);return item
    def delete(self, name):
        with self.lock,state_lock(self.path):self._write([item for item in self.list() if item['name']!=name])
        return {'ok':True}
    def get(self, name):
        item=next((item for item in self.list() if item['name']==name),None)
        if item is None:raise ValueError('Skill not found. Choose an existing skill.')
        return item

    def import_markdown(self,text,source='uploaded SKILL.md'):
        from skill_markdown import parse_skill
        item=parse_skill(text,source)
        with self.lock,state_lock(self.path):
            items=self.list()
            if len(items)>=50 or any(x['name']==item['name'] for x in items):raise ValueError('Skill already exists or the library is full.')
            candidates=items+[item];self._resolve(item['name'],candidates,None)
            self._write(candidates)
        return item

    @property
    def export_dir(self):
        return self.path.parent/'agent-skills-export'

    def export_bundle(self,item):
        """Write a reusable .skill procedure bundle into the export folder."""
        self._validate(item.get('name'),item.get('instructions'))
        clean={key:item[key] for key in ('name','instructions','description','source','required_tools','dependencies') if key in item}
        self.export_dir.mkdir(parents=True,exist_ok=True)
        path=self.export_dir/(clean['name']+'.skill')
        atomic_text(path,json.dumps(clean,ensure_ascii=False,indent=2))
        return path

    def export_skill(self,name):
        return self.export_bundle(self.get(name))

    def import_bundles(self):
        """Reuse .skill bundles from the export folder; existing names and a full library are skipped."""
        if not self.export_dir.is_dir():return 0
        imported=0
        with self.lock,state_lock(self.path):
            items=self.list()
            for path in sorted(self.export_dir.glob('*.skill')):
                try:bundle=json.loads(path.read_text(encoding='utf-8'))
                except (OSError,ValueError):continue
                if not isinstance(bundle,dict):continue
                name,instructions=bundle.get('name'),bundle.get('instructions')
                try:self._validate(name,instructions)
                except ValueError:continue
                if len(items)>=50 or any(x['name']==name for x in items):continue
                clean={'name':name,'instructions':instructions.strip(),'source':'imported .skill'}
                description=bundle.get('description','')
                if isinstance(description,str) and len(description)<=600:clean['description']=description
                for key in ('required_tools','dependencies'):
                    value=bundle.get(key,[])
                    if isinstance(value,list) and len(value)<=30 and all(isinstance(v,str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,120}',v) for v in value):
                        clean[key]=value
                items.append(clean);imported+=1
            if imported:self._write(items)
        return imported

    def _resolve(self,name,items,tools,visiting=None):
        visiting=set() if visiting is None else visiting
        if name in visiting:raise ValueError('Skill dependency cycle detected.')
        visiting.add(name)
        item=next((x for x in items if x['name']==name),None)
        if item is None:raise ValueError('Missing required skill: '+str(name))
        if tools is not None:
            missing=set(item.get('required_tools',[]))-set(tools)
            if missing:raise ValueError('Skill requires unavailable tools: '+', '.join(sorted(missing)))
        dependencies=[self._resolve(dep,items,tools,set(visiting)) for dep in item.get('dependencies',[])]
        return {**item,'dependency_guidance':dependencies}

    def resolve(self,names,tools,tolerant=False):
        """Resolve several skills into procedures, keeping order and dropping duplicates."""
        items=self.list()
        wanted=[names] if isinstance(names,str) else list(names or [])
        result=[];seen=set()
        for name in wanted:
            if not isinstance(name,str) or not name.strip() or name in seen:continue
            seen.add(name)
            try:result.append(self._resolve(name,items,tools))
            except ValueError:
                if not tolerant:raise
        return result

    STOPWORDS={'the','and','for','with','that','this','from','then','than','into','about','your','you','are','was','will','have','has','its','can','all','not','use','each','once','more','most','other','very','when','where','which','while','after','before','new','old','out','off','per','via'}
    # Every starter skill repeats the same scaffolding ("read the current instructions", "ask",
    # "keep", "app"), so a shared term proves nothing. A long goal used to attach three unrelated
    # procedures on words like that, and the repair skill then rewrote the plan's first steps.
    DISTINCTIVE_SHARE=0.1
    MIN_DISTINCTIVE_MATCHES=2
    MIN_GOAL_COVERAGE=0.1

    def relevant(self,goal,limit=3):
        """Name the installed skills whose own wording matches a goal, most specific match first."""
        words=set(re.findall(r'[a-z0-9]{3,}',str(goal).lower()))-self.STOPWORDS
        if not words:return []
        library=[(str(item.get('name','')),
                  set(re.findall(r'[a-z0-9]{3,}',(str(item.get('name',''))+' '+str(item.get('instructions',''))).lower()))-self.STOPWORDS)
                 for item in self.list()]
        if not library:return []
        frequency={}
        for _,tokens in library:
            for token in tokens:frequency[token]=frequency.get(token,0)+1
        shared=max(1,round(self.DISTINCTIVE_SHARE*len(library)))
        scored=[]
        for name,tokens in library:
            distinctive=[token for token in words&tokens if frequency[token]<=shared]
            # Two terms that belong to this skill, and enough of them that the goal is really
            # about the skill rather than passing near it on the way to something else.
            if len(distinctive)<self.MIN_DISTINCTIVE_MATCHES:continue
            if len(distinctive)/len(words)<self.MIN_GOAL_COVERAGE:continue
            # A term every skill already uses separates nothing, so weight each match by how rare it is here.
            scored.append((-round(sum(1.0/frequency[token] for token in distinctive),4),name))
        return [name for _,name in sorted(scored)[:limit]]
