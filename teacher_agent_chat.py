"""Teacher chat bridge to real Agent tasks; plans stop at existing approvals."""
import re
import copy
import threading
import time
from pathlib import Path
from agent_runtime import runtime,digest,IMAGE_CREATION_REQUEST
from native_consent import confirm as native_confirm


class TeacherAgentChat:
    def __init__(self,agent=runtime):
        self.agent=agent;self.lock=threading.RLock();self.jobs={};self.latest={};self.pending={};self.schedules={}
        from companion_task_control import CompanionTaskControls
        self.controls=CompanionTaskControls(self)

    def _worker(self,identifier,model,decision=None,resume=False,wait_for_install=False):
        try:
            if wait_for_install:
                import comfy_tools
                while True:
                    state = comfy_tools.install_state()
                    if self.agent.state(identifier)['status'] != 'ready':
                        return
                    if state['phase'] in ('ready', 'installed'):
                        break
                    if state['phase'] not in ('downloading', 'unpacking', 'checkpoint'):
                        raise ValueError(state.get('error') or 'Image setup stopped. Retry from Settings.')
                    time.sleep(1)
            if decision:
                action,approved,expected=decision
                result=self.agent.decide(action,approved,expected_digest=expected)
                if not approved:return
                if result.get('run',{}).get('status') in ('failed','cancelled','completed','awaiting_approval'):return
                if result.get('action',{}).get('tool')=='local_app.close':return
                if result.get('action',{}).get('tool','').startswith('local_app.') and result.get('run',{}).get('companion_request',{}).get('kind') in ('inspect','page-action'):
                    self._describe_page(identifier,model,result['action']['result']);return
            if resume:self.agent.resume(identifier,model)
            else:self.agent.plan(identifier,model)
        except Exception as error:
            with self.lock:self.jobs[identifier]['error']=str(error)[:350] if isinstance(error,ValueError) else 'Task planning failed. Open Agent mode for details; nothing is marked complete.'
        finally:
            with self.lock:self.jobs[identifier]['running']=False

    def launch(self,identifier,model,decision=None,resume=False,wait_for_install=False):
        with self.lock:
            if identifier in self.jobs and self.jobs[identifier]['running']:raise ValueError('This task is still planning or running.')
            self.jobs[identifier]={'running':True,'error':''}
            thread=threading.Thread(target=self._worker,args=(identifier,model,decision,resume,wait_for_install),daemon=True,name='SakuraTeacherTask')
            self.jobs[identifier]['thread']=thread;thread.start()
        return self.status(identifier)

    def status(self,identifier):
        with self.lock:
            job=self.jobs.get(identifier,{})
            running=job.get('running',False);error=job.get('error','')
        run=self.agent.state(identifier)
        running=running or run['status'] in ('running','planning','pausing','cancelling')
        pending=next((s for s in reversed(run['steps']) if s.get('status')=='pending'),None)
        observation=run.get('companion_observation')
        latest_view=next((s.get('result') for s in reversed(run['steps']) if s.get('tool','').startswith('local_app.') and isinstance(s.get('result'),dict) and s['result'].get('snapshot')),None)
        if observation and latest_view and observation.get('snapshot')!=latest_view.get('snapshot'):observation=None
        return {'id':identifier,'run':run,'planning':running,'error':error,'pending':pending,'observation':observation}

    def prepare_inspection(self,identifier,text,model):
        from agent_local_app import authorization
        authorization(self.agent.state(identifier))
        self.agent.reopen_for_companion(identifier,text,'inspect')
        state=self.agent.propose(identifier,'local_app.inspect',{},'The user asked to inspect this task webpage from Companion.')
        action=state['steps'][-1]
        with self.lock:self.jobs[identifier]={'running':False,'error':''}
        if self.agent._auto_allowed(action):self.launch(identifier,model,(action['id'],True,digest(action)))
        return state

    def page_action(self,identifier,tool,args,model):
        if tool not in ('local_app.click','local_app.fill','local_app.scroll','local_app.drag'):raise ValueError('Choose an available task-page control.')
        self.agent.reopen_for_companion(identifier,'Use the selected task-page control: '+tool,'page-action')
        state=self.agent.propose(identifier,tool,args,'Requested through the Companion task webpage controls.')
        action=state['steps'][-1]
        with self.lock:self.jobs[identifier]={'running':False,'error':''}
        if self.agent._auto_allowed(action):self.launch(identifier,model,(action['id'],True,digest(action)))
        return self.controls.reply(state,'Task-page action prepared. Review it below if approval is required.')

    def _describe_page(self,identifier,model,snapshot):
        from agent_local_app import describe_view
        reading=snapshot.get('visual_observation') or describe_view(model,self.agent.local_browser,identifier,snapshot)
        with self.agent.lock:
            run=self.agent.runs.get(identifier)
            if not run or run['status'] in ('cancelled','cancelling','paused','pausing'):return
            run['companion_observation']={**reading,'url':snapshot.get('url',''),'snapshot':snapshot.get('snapshot',''),'at':time.time()}
            self.agent._save_runs()

    def decide(self,identifier,action,approved,model):
        if type(approved) is not bool:raise ValueError('Choose Approve or Reject.')
        state=self.status(identifier)
        if not state['pending'] or state['pending']['id']!=action:raise ValueError('This action changed or is no longer pending. Refresh the task.')
        expected=None
        if approved:
            with self.agent.lock:pending=copy.deepcopy(self.agent.actions.get(action))
            if not pending:raise ValueError('This action is no longer pending.')
            expected=digest(pending)
            if self.agent.approval_policy()['mode']!='full' and not native_confirm('Run Companion Agent action',pending):raise ValueError('Native approval rejected. Nothing was executed.')
        return self.launch(identifier,model,(action,approved,expected))

    def schedule(self,identifier,approved):
        if approved is not True:raise ValueError('Approve the exact recurring workflow first.')
        self.status(identifier)
        with self.lock:proposal=self.schedules.get(identifier)
        if not proposal:raise ValueError('Ask to repeat this completed task at an interval first.')
        run=self.agent.state(identifier)
        if digest(run['steps'])!=proposal['steps_hash']:raise ValueError('The task changed. Ask for a fresh schedule proposal.')
        if not native_confirm('Schedule Companion workflow',{'goal':run['goal'],'minutes':proposal['minutes'],'steps':run['steps']}):raise ValueError('Native approval rejected. No workflow was scheduled.')
        scheduler=getattr(self.agent,'chat_automations',None)
        if scheduler is None:raise ValueError('The Agent scheduler is not available.')
        with self.lock:
            if self.schedules.get(identifier) is not proposal:raise ValueError('This schedule approval was already used or changed.')
            self.schedules.pop(identifier)
        try:return scheduler.create(identifier,run['goal'][:100],proposal['minutes'],True)
        except Exception:
            with self.lock:self.schedules.setdefault(identifier,proposal)
            raise

    def default_workspace(self, cfg=None):
        """Where a job asked for in chat runs when the request names no folder.

        Asking for a folder before anything happens is what turned a spoken request into an
        interrogation. Documents is the default; a saved setting wins, and a path in the
        request still wins over both.
        """
        from pathlib import Path
        saved = str((cfg or {}).get('agent_default_workspace') or '').strip()
        for candidate in (saved, str(Path.home() / 'Documents'), str(Path.home())):
            if not candidate:
                continue
            try:
                if Path(candidate).expanduser().is_dir():
                    return candidate
            except OSError:
                continue
        return ''

    def handle(self,text,cfg,model,payload):
        if cfg.get('conversation_mode')!='teacher' or model is None or getattr(model,'tracking_only',False) is True:return None
        if any(payload.get(k) for k in ('screen_reaction','screen_observation','camera_reaction','ai_vtuber','attachments')):return None
        try:
            # An explicit desktop action can also match an old task title.
            from agent_computer_use import single_request, available
            desktop_request=single_request(text)
            controlled=None if desktop_request else self.controls.handle(text,cfg,model,payload)
            if controlled is not None:return controlled
        except (ValueError,OSError) as error:return {'reply':str(error)[:500],'audio':None}
        channel='phone' if payload.get('phone') else 'desktop'
        with self.lock:latest=self.latest.get(channel);pending=self.pending.get(channel)
        if re.fullmatch(r'(?:show |check |what is |what is the |what\'s the )?(?:task status|agent task status)[?.! ]*',text,re.I) and latest:
            state=self.status(latest);return {'reply':'Your task is '+state['run']['status']+'.','agent_task':{'id':latest},'audio':None}
        interval=re.search(r'\bevery\s+(?:(\d+)\s+)?(minutes?|hours?|days?)\b',text,re.I)
        repeat=bool(re.search(r'\b(?:repeat|schedule|run|automate)\b.{0,35}\b(?:this|that|the) (?:task|workflow)\b',text,re.I))
        if repeat and interval and latest:
            if payload.get('phone') and not (cfg.get('computer_control_enabled') and cfg.get('phone_system_access_enabled')):
                return {'reply':'Enable computer access and phone system access on the PC before scheduling a PC workflow from the phone.','audio':None}
            minutes=int(interval.group(1) or 1)*({'minute':1,'hour':60,'day':1440}[interval.group(2).lower().rstrip('s')])
            if not 5<=minutes<=43200:return {'reply':'Choose an interval from 5 minutes to 30 days.','audio':None}
            run=self.agent.state(latest)
            if run['status']!='completed' or not run['steps'] or any(s['status']!='completed' for s in run['steps']):
                return {'reply':'Finish and review this task first. Only its successfully completed steps can become a recurring workflow.','agent_task':{'id':latest},'audio':None}
            with self.lock:self.schedules[latest]={'minutes':minutes,'steps_hash':digest(run['steps'])}
            return {'reply':f'Review repeating this completed workflow every {minutes} minutes. It is not scheduled yet. Sakura must be running; file edits and service changes will still require approval.','agent_task':{'id':latest,'schedule_minutes':minutes},'audio':None}
        from conversation_modes import work_request
        # Calendar conversation already has a separate confirmation-based backend.
        if re.search(r'\b(?:calendar|birthday|meeting|appointment|interview|remind(?:er)?)\b',text,re.I) and not re.search(r'\b(?:app|application|script|website|bot|agent)\b',text,re.I):return None
        # A Drive search is a read, answered by drive_chat; it must not become an Agent task.
        from drive_chat import drive_request
        if drive_request(text):return None
        if desktop_request and not cfg.get('computer_control_enabled'):
            return {'reply':'Computer control is off. Enable computer access in Settings before requesting a desktop task. Nothing was captured.', 'audio':None}
        if desktop_request and not available():
            return {'reply':'Desktop capture and window listing are available on Windows and macOS.', 'audio':None}
        path=re.search(r'(?i)([A-Z]:[\\/][^"\n]*?)(?:"|$)',text)
        goal=text
        if pending and time.monotonic()-pending['created']<900 and path:
            goal=pending['goal']
        elif (not desktop_request and not work_request(text)) or re.search(r'\b(?:dance|sing|voice|tracking|transparency|model|camera)\b',text,re.I):return None
        if payload.get('phone') and not (cfg.get('computer_control_enabled') and cfg.get('phone_system_access_enabled')):
            return {'reply':'Enable computer access and phone system access on the PC before creating a PC Agent task from the phone. Nothing has run.','audio':None}
        providers=re.findall(r'\b(playwright|nuclei)\b',goal,re.I)
        setup_requested=bool(providers and re.search(r'\b(?:install|add|set up|setup|enable|integrate)\b',goal,re.I))
        from config import BASE_DIR
        workspace=path.group(1).strip().rstrip(' .') if path else (str(BASE_DIR) if setup_requested else None)
        working_in_default=False
        if not workspace:
            # The job runs instead of stalling on a folder question. A path in the request still wins,
            # and an installation task keeps the install folder.
            workspace=self.default_workspace(cfg)
            working_in_default=bool(workspace)
        if not workspace:
            with self.lock:self.pending[channel]={'goal':goal,'created':time.monotonic()}
            return {'reply':'I can create an Agent task for that. Which folder should I use as its workspace? Send the full folder path, for example C:\\Users\\you\\Documents\\MyProject. I have not run the task yet.','audio':None}
        try:
            run=self.agent.new_run(goal,workspace,True)
            self.controls.select(run['id'],channel)
            with self.lock:self.pending.pop(channel,None)
            if setup_requested and len(set(name.lower() for name in providers))==1:
                provider=providers[0].lower()
                self.agent.propose(run['id'],'integrations.setup',{'provider':provider},'Prepare the tool you asked to add; secrets must be entered in Connections, never chat.')
                with self.lock:self.jobs[run['id']]={'running':False,'error':''}
                return {'reply':'I prepared '+provider+' setup as an Agent task. Review and approve the step below. I will report it ready only after checking the result.','agent_task':{'id':run['id']},'audio':None}
            self.launch(run['id'],model)
            if desktop_request:
                target = 'a window list' if desktop_request == 'computer.windows' else 'a screenshot'
                if desktop_request == 'computer.find_control':
                    target='a visual control lookup'
                if desktop_request == 'computer.click_control':
                    target='a click'
                return {'reply':'Review the request for '+target+' in Agent.', 'agent_task':{'id':run['id']}, 'audio':None}
            where=('' if not working_in_default else
                   ' I am working in '+(Path(workspace).name or workspace)+'; name another folder any time and I will use it.')
            return {'reply':'Created an Agent task and started planning.'+where+' Progress and any required approvals appear below; changes have not been approved automatically.','agent_task':{'id':run['id']},'audio':None}
        except (ValueError,OSError) as error:return {'reply':'I could not create that task: '+str(error)[:300],'audio':None}

    def image_request(self,text,cfg,model,payload):
        """Hand a "draw me an image" chat line to the Agent ComfyUI tools with a default image folder.

        The GPU step is never auto-approved, so the task can be created in Friend mode too, not only
        Teacher mode, without running anything: the user still clicks Approve on comfy.start and image.generate.
        With no ComfyUI on the PC the download starts by itself, because asking for a picture is the
        consent for the ~4 GB it needs; the reply names the size and the Install panel can still stop it.
        """
        if model is None or getattr(model,'tracking_only',False) is True or not IMAGE_CREATION_REQUEST.search(text):return None
        if payload.get('phone') and not (cfg.get('computer_control_enabled') and cfg.get('phone_system_access_enabled')):
            return {'reply':'Enable computer access and phone system access on the PC before creating a PC Agent task from the phone. Nothing has run.','audio':None}
        import comfy_tools
        setup = None
        if not comfy_tools.available():
            # Discussing how to draw, or quoting a prompt, must not start a multi-GB download.
            if not re.match(r"^\s*(?:(?:hey\s+)?sakura[,!\s]+)?(?:please\s+)?(?:(?:can|could|would|will) you\s+)?(?:please\s+)?(?:generate|create|draw|make|design|render)\b", text, re.I):
                return None
            if payload.get('phone'):
                return {'reply': 'Finish ComfyUI setup in Settings on the PC before requesting a picture from the phone.', 'audio': None}
            plan = comfy_tools.install_plan()
            if not plan.get('already') and not plan['ok']:
                return {'reply': 'I cannot finish image setup. '
                                 'Sakura cannot install it in this folder: ' + ' '.join(plan['problems']) +
                                 '. Nothing has run.', 'audio': None}
            state = comfy_tools.install_start()
            if state.get('phase') in ('refused', 'failed', 'cancelled'):
                return {'reply': 'ComfyUI setup stopped. ' + (state.get('error') or ' '.join(state.get('problems') or [])), 'audio': None}
            if state.get('phase') not in ('installed', 'ready'):
                setup = plan
        images_dir=self.agent.store_path.parent/'generated-images'
        try:images_dir.mkdir(parents=True,exist_ok=True)
        except OSError as error:return {'reply':'I could not make a folder for the image: '+str(error)[:200],'audio':None}
        channel='phone' if payload.get('phone') else 'desktop'
        try:
            run=self.agent.new_run(text,str(images_dir),True)
            self.controls.select(run['id'],channel)
            with self.lock:self.pending.pop(channel,None)
            self.launch(run['id'],model,wait_for_install=bool(setup))
            if setup:
                what = 'the 2.1 GB default checkpoint' if setup.get('partial') else 'the 2 GB portable and its 2.1 GB default checkpoint'
                return {'reply': 'I am setting up ComfyUI with ' + what + '. You can cancel in Settings. '
                        'I will continue this image task when setup finishes. Review the GPU step before drawing.',
                        'comfy_install': setup, 'agent_task': {'id': run['id']}, 'audio': None}
            return {'reply':'I started an image task using the ComfyUI on this PC. Open the task in Agent to review the GPU step; the finished picture is saved in '+str(images_dir)+'.','agent_task':{'id':run['id']},'audio':None}
        except (ValueError,OSError) as error:return {'reply':'I could not start that image: '+str(error)[:300],'audio':None}


teacher_agent_chat=TeacherAgentChat()
