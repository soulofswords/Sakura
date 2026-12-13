"""Explicit Companion task selection/lifecycle, without inventing task state."""
import json
import re
import secrets
import threading
import time
from pathlib import Path
from atomic_state import atomic_text,state_lock
from agent_history import redact_text


def words(value):
    return re.findall(r'[\w]+',str(value).casefold().replace('’',"'").replace("'",''))


class CompanionTaskControls:
    def __init__(self,bridge):
        self.bridge=bridge;self.lock=threading.RLock();self.deletions={}
        self.path=bridge.agent.store_path.parent/'companion-task-selection.json'
        try:
            data=json.loads(self.path.read_text(encoding='utf-8'))
            self.selected={k:v for k,v in data.items() if k in ('desktop','phone') and isinstance(v,str) and re.fullmatch('[a-f0-9]{32}',v)}
        except (OSError,ValueError,TypeError):self.selected={}

    def select(self,identifier,channel='desktop'):
        run=self.bridge.agent.state(identifier)
        with self.lock:
            if self.selected.get(channel)!=identifier:self.deletions.pop(channel,None)
            self.selected[channel]=identifier
            with state_lock(self.path):atomic_text(self.path,json.dumps(self.selected))
        with self.bridge.lock:self.bridge.latest[channel]=identifier
        return run

    def resolve(self,target='',channel='desktop'):
        runs=self.bridge.agent.states()
        generic={'','it','this','that','there','inside it','this task','that task','the task','my task','current task','the current task','latest task','last task','task','agent task','task status','the page','that page','this page','its page','the app','that app','this app','its webpage'}
        target=target.strip().strip('"“”').strip()
        if target.casefold() in ('last task','latest task') and runs:
            return self.select(max(runs,key=lambda r:r.get('updated_at',r.get('created_at',0)))['id'],channel)
        if target.casefold() in generic:
            with self.bridge.lock:identifier=self.bridge.latest.get(channel)
            identifier=identifier or self.selected.get(channel)
            if identifier and any(r['id']==identifier for r in runs):return self.select(identifier,channel)
            if not runs:raise ValueError('There are no open Agent tasks. Describe a task and its workspace first.')
            if len(runs)==1:return self.select(runs[0]['id'],channel)
            raise ValueError('Choose which task first: '+self.choices(runs))
        exact=[r for r in runs if r['id']==target or (len(target)>=6 and r['id'].startswith(target))]
        if not exact:
            tokens=[w for w in words(target) if w not in {'the','my','task','agent','project','app','status','doing','is','of','for','please'}]
            def matches(run):
                label=words(str(run.get('title',''))+' '+run['goal'])
                return tokens and all(w in label or w+'s' in label or (w.endswith('s') and w[:-1] in label) for w in tokens)
            exact=[r for r in runs if matches(r)]
        if len(exact)!=1:raise ValueError(('Several tasks match. Choose one: ' if exact else 'No task matched. Available tasks: ')+self.choices(exact or runs))
        return self.select(exact[0]['id'],channel)

    @staticmethod
    def choices(runs):
        return '; '.join(str(r.get('title') or r['goal'])[:75]+' ['+r['id'][:8]+']' for r in runs[:10])

    def summary(self,run):
        steps=run.get('steps',[]);completed=sum(s.get('status')=='completed' for s in steps)
        lines=[str(run.get('title') or run['goal'])[:160]+': '+run['status']+'.',str(completed)+' of '+str(len(steps))+' steps completed.']
        if steps:
            last=steps[-1];result=last.get('result') or {}
            lines.append('Latest step: '+last['tool']+' — '+last['status']+'.')
            if isinstance(result,dict) and result.get('error'):lines.append('Recorded error: '+str(result['error'])[:500])
        if run.get('summary'):lines.append('Last recorded report: '+str(run['summary'])[:700])
        return redact_text('\n'.join(lines))

    def reply(self,run,text=None,**extra):
        return {'reply':text or self.summary(run),'agent_task':{'id':run['id'],**extra},'audio':None}

    def control(self,identifier,operation,model=None,confirmation=None,channel='desktop'):
        agent=self.bridge.agent;run=agent.state(identifier)
        if operation=='select':return self.reply(self.select(identifier,channel))
        if operation=='pause':
            if run['status']=='awaiting_approval':return self.reply(run,'This task is already waiting for approval; no next step will run until you decide.')
            return self.reply(agent.pause(identifier))
        if operation=='cancel':return self.reply(agent.cancel(identifier))
        if operation=='resume':
            self.select(identifier,channel)
            if model is None:raise ValueError('Select an AI model before resuming.')
            if run['status'] in ('awaiting_approval','running','planning','pausing','cancelling'):raise ValueError('Wait for the current step or resolve its approval before resuming.')
            self.bridge.launch(identifier,model,resume=True)
            return self.reply(agent.state(identifier),'Resuming this existing task. Its workspace, previous steps and approval policy are retained.')
        if operation=='delete':
            from agent_runtime import digest
            with self.lock:
                proposal=self.deletions.get(channel)
                if confirmation:
                    if not proposal or not secrets.compare_digest(str(confirmation),proposal['token']) or proposal['id']!=identifier or time.monotonic()>proposal['expires']:raise ValueError('Ask to delete this task again; its confirmation expired or changed.')
                    if digest(run)!=proposal['digest']:self.deletions.pop(channel,None);raise ValueError('The task changed. Review a fresh deletion confirmation.')
                    if not agent.delete_run(identifier):raise ValueError('Task not found.')
                    self.deletions.pop(channel,None)
                    if self.selected.get(channel)==identifier:
                        self.selected.pop(channel,None)
                        with state_lock(self.path):atomic_text(self.path,json.dumps(self.selected))
                    with self.bridge.lock:
                        if self.bridge.latest.get(channel)==identifier:self.bridge.latest.pop(channel,None)
                        self.bridge.jobs.pop(identifier,None);self.bridge.schedules.pop(identifier,None)
                    return {'reply':'Deleted the task and its archived record. Workspace files and the app server were not deleted or stopped.','task_deleted':identifier,'audio':None}
                if identifier in agent.active_runs or self.bridge.jobs.get(identifier,{}).get('running') or run['status'] in ('running','planning','pausing','cancelling','awaiting_approval'):raise ValueError('Cancel the active or pending task, wait for it to stop, then delete it.')
                token=secrets.token_urlsafe(24)
                self.deletions[channel]={'id':identifier,'token':token,'digest':digest(run),'expires':time.monotonic()+120}
            return self.reply(run,'Delete '+str(run.get('title') or run['goal'])[:160]+'? This removes its task/history records, not workspace files. Confirm below or say “yes, delete that task”.',delete_confirmation=token)
        raise ValueError('Choose select, pause, resume, cancel or delete.')

    def handle(self,text,cfg,model,payload):
        channel='phone' if payload.get('phone') else 'desktop'
        value=re.sub(r'\s+',' ',text.strip()).rstrip('.!?').replace('’',"'")
        proposal=self.deletions.get(channel)
        if proposal and payload.get('phone') and not (cfg.get('computer_control_enabled') and cfg.get('phone_system_access_enabled')):
            with self.lock:self.deletions.pop(channel,None)
            return {'reply':'Enable computer and phone system access before controlling PC tasks.','audio':None}
        if proposal and value.casefold() in ('yes','yes please','confirm'):
            return self.control(proposal['id'],'delete',confirmation=proposal['token'],channel=channel)
        if proposal and value.casefold() in ('no','no thanks','cancel delete','never mind','nevermind'):
            with self.lock:self.deletions.pop(channel,None)
            return {'reply':'Deletion cancelled. The task and its files were kept.','audio':None}
        # Terse follow-ups about the job just started: that is how a person continues a conversation
        # with an assistant, instead of restating the task name every time.
        bare=re.fullmatch(r'(?:so |and |ok |okay )?(?:please )?(?:continue|keep going|carry on|status|progress|update'
                          r'|any progress|what happened|what is happening|why did (?:it|that) fail|did (?:it|that) work'
                          r'|is it done|are we done|what next|what is next)[?.! ]*',value,re.I)
        if bare:
            # Only the task started in this conversation counts. The selection file survives restarts,
            # and resuming a run from a previous session off a bare "continue" relaunched a dead job.
            with self.bridge.lock:
                identifier=self.bridge.latest.get(channel)
            if identifier:
                try: run=self.bridge.agent.state(identifier)
                except ValueError: run=None
                if run:
                    if re.search(r'continue|keep going|carry on',bare.group(0),re.I):
                        if run['status'] in ('ready','paused','failed','cancelled'):
                            return self.control(identifier,'resume',model,channel=channel)
                        return self.reply(run,'This task is already '+run['status']+'; there is nothing to resume right now.')
                    return self.reply(run)
            return None
        follow=re.fullmatch(r'(?:in|on) (.+?),\s*(.{3,2000})',value,re.I)
        if follow:
            try:run=self.resolve(follow.group(1),channel)
            except ValueError as error:
                if re.search(r'\b(?:task|page|webpage|app)\b',follow.group(1),re.I):return {'reply':str(error),'audio':None}
                return None
            if payload.get('phone') and not (cfg.get('computer_control_enabled') and cfg.get('phone_system_access_enabled')):return {'reply':'Enable computer and phone system access before controlling PC tasks.','audio':None}
            from agent_local_app import authorization
            try:authorization(run)
            except ValueError as error:return self.reply(run,str(error))
            self.bridge.agent.reopen_for_companion(run['id'],follow.group(2))
            self.bridge.launch(run['id'],model)
            return self.reply(self.bridge.agent.state(run['id']),'Continuing this existing task with your request. I will inspect its real page and use its controls under your approval policy.')
        if re.fullmatch(r'(?:show|list)(?: me)? (?:my |the |all )?(?:agent )?tasks',value,re.I):
            if payload.get('phone') and not (cfg.get('computer_control_enabled') and cfg.get('phone_system_access_enabled')):return {'reply':'Enable computer and phone system access before reading PC tasks.','audio':None}
            rows=self.bridge.agent.states()
            return {'reply':'Your Agent tasks: '+self.choices(rows) if rows else 'There are no open Agent tasks.',
                    'agent_tasks':[{'id':r['id'],'title':str(r.get('title') or r['goal'])[:160],'status':r['status']} for r in rows[:30]],'audio':None}
        if re.fullmatch(r'(?:yes[, ]+)?(?:confirm delete|delete it|delete that task|yes delete it)',value,re.I):
            proposal=self.deletions.get(channel)
            if proposal:return self.control(proposal['id'],'delete',confirmation=proposal['token'],channel=channel)
        match=re.fullmatch(r'(?:please |(?:can|could) you )?(pause|resume|continue|cancel|stop|delete|remove|select|inspect|check|show|view|look at|interact with|use)\s+(.+)',value,re.I)
        vision=re.fullmatch(r'(?:what (?:do|can) (?:you|u) see|can (?:you|u) see)(?: in| on)?\s+(.+)',value,re.I)
        status=re.fullmatch(r'(?:what is|what\'s|how is) (.+?)(?: doing| progressing| status)?',value,re.I)
        if not match and not status and not vision:return None
        verb,target=('view',vision.group(1)) if vision else (match.group(1).lower(),match.group(2)) if match else ('check',status.group(1))
        # Do not consume ordinary app/file commands or unrelated questions.
        mentioned=bool(re.search(r'\b(?:task|page|webpage)\b',target,re.I))
        if not mentioned and len(words(target))<2 and not re.fullmatch('[a-f0-9]{6,32}',target):return None
        try:run=self.resolve(target,channel)
        except ValueError as error:
            if mentioned:return {'reply':str(error),'audio':None}
            return None
        if payload.get('phone') and not (cfg.get('computer_control_enabled') and cfg.get('phone_system_access_enabled')):
            return {'reply':'Enable computer access and phone system access on the PC before changing its tasks.','audio':None}
        if verb in ('pause','resume','continue','cancel','stop','delete','remove','select'):
            return self.control(run['id'],{'continue':'resume','stop':'cancel','remove':'delete'}.get(verb,verb),model,channel=channel)
        # Explicit page inspection is distinguished from merely checking status.
        wants_page=verb in ('inspect','view','look at','interact with','use') or bool(re.search(r'\b(?:page|webpage)\b',target,re.I))
        if wants_page:
            if payload.get('phone') and not (cfg.get('computer_control_enabled') and cfg.get('phone_system_access_enabled')):return {'reply':'Enable computer and phone system access before opening a PC task webpage.','audio':None}
            from agent_local_app import authorization
            try:authorization(run)
            except ValueError as error:return self.reply(run,str(error))
            if verb in ('interact with','use'):
                return self.reply(run,'Selected this task. Tell me what you want to do in its webpage, such as track the ISS or zoom the globe. Actions will use its real controls and your approval policy.')
            self.bridge.prepare_inspection(run['id'],text,model)
            return self.reply(self.bridge.agent.state(run['id']),'I prepared a live inspection of this task webpage. Its screenshot, controls and reading will appear below after any required approval.')
        return self.reply(run)
