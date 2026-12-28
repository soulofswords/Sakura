import json
from unittest.mock import Mock,patch
from teacher_agent_chat import TeacherAgentChat
from agent_runtime import AgentRuntime
from agent_connections import Connections


def runtime_at(tmp_path):
    return AgentRuntime(Connections(tmp_path/'connections.json'),store_path=tmp_path/'tasks.json')


def test_teacher_creates_actual_saved_task_and_waits_for_approval(tmp_path):
    runtime=runtime_at(tmp_path);bridge=TeacherAgentChat(runtime)
    model=Mock();model._request_raw.return_value=json.dumps({'tool':'shell.run','arguments':{'command':'Write-Output hello'},'reason':'Test'})
    result=bridge.handle('Build an app in "'+str(tmp_path)+'"',{'conversation_mode':'teacher'},model,{})
    assert 'agent_task' in result
    identifier=result['agent_task']['id']
    bridge.jobs[identifier]['thread'].join(5)
    state=bridge.status(identifier)
    assert state['pending']['tool']=='shell.run'
    assert state['run']['status']=='awaiting_approval'
    assert state['pending'].get('result') is None
    assert (tmp_path/'tasks.json').exists()


def test_friend_never_creates_tasks_and_calendar_uses_existing_handler(tmp_path):
    runtime=runtime_at(tmp_path);bridge=TeacherAgentChat(runtime)
    assert bridge.handle('Make an app',{'conversation_mode':'friend'},Mock(),{}) is None
    assert bridge.handle('Add interview tomorrow at 11 am',{'conversation_mode':'teacher'},Mock(),{}) is None
    assert runtime.states()==[]


def test_workspace_question_does_not_run_anything(tmp_path):
    runtime=runtime_at(tmp_path);bridge=TeacherAgentChat(runtime);model=Mock()
    bridge.default_workspace=lambda cfg: None
    result=bridge.handle('Make a trading app',{'conversation_mode':'teacher'},model,{})
    assert 'Which folder' in result['reply'];assert runtime.states()==[];model._request_raw.assert_not_called()


def test_reject_is_bound_to_the_current_chat_task(tmp_path):
    runtime=runtime_at(tmp_path);bridge=TeacherAgentChat(runtime)
    run=runtime.new_run('Test',str(tmp_path),False);bridge.jobs[run['id']]={'running':False,'error':''}
    runtime.propose(run['id'],'shell.run',{'command':'Write-Output hello'},'Test')
    import pytest
    with pytest.raises(ValueError):bridge.decide(run['id'],'made-up-id',True,Mock())
    with patch.object(runtime,'_execute') as execute:
        action=bridge.status(run['id'])['pending']['id'];bridge.decide(run['id'],action,False,Mock());bridge.jobs[run['id']]['thread'].join(3)
        execute.assert_not_called();assert runtime.state(run['id'])['steps'][-1]['status']=='rejected'


def test_repeating_task_requires_a_reviewed_completed_workflow(tmp_path):
    runtime=runtime_at(tmp_path);bridge=TeacherAgentChat(runtime)
    run=runtime.new_run('Research market',str(tmp_path),False);bridge.jobs[run['id']]={'running':False,'error':''};bridge.latest['desktop']=run['id']
    result=bridge.handle('Repeat this task every 30 minutes',{'conversation_mode':'teacher'},Mock(),{})
    assert 'Finish and review' in result['reply'];assert not bridge.schedules
    with runtime.lock:
        runtime.runs[run['id']]['status']='completed';runtime.runs[run['id']]['steps']=[{'id':'done','tool':'web.search','arguments':{'query':'example'},'status':'completed'}]
    result=bridge.handle('Repeat this task every 30 minutes',{'conversation_mode':'teacher'},Mock(),{})
    assert result['agent_task']['schedule_minutes']==30
    scheduler=Mock();scheduler.create.return_value={'minutes':30};runtime.chat_automations=scheduler
    import pytest
    with pytest.raises(ValueError):bridge.schedule(run['id'],False)
    scheduler.create.assert_not_called()
    with patch('teacher_agent_chat.native_confirm',return_value=True):bridge.schedule(run['id'],True)
    scheduler.create.assert_called_once_with(run['id'],'Research market',30,True)
    with pytest.raises(ValueError):bridge.schedule(run['id'],True)
    assert scheduler.create.call_count==1


def test_phone_does_not_gain_pc_tools_from_teacher_mode_alone(tmp_path):
    runtime=runtime_at(tmp_path);bridge=TeacherAgentChat(runtime)
    result=bridge.handle('Build an app',{'conversation_mode':'teacher'},Mock(),{'phone':True})
    assert 'phone system access' in result['reply'];assert runtime.states()==[]


def test_teacher_chat_endpoint_creates_bridge_response_not_hallucinated_claim(tmp_path):
    import asyncio,app
    model=Mock();bridge_result={'reply':'Created a real Agent task.','audio':None,'agent_task':{'id':'test-id'}}
    with patch.object(app,'get_settings',return_value={'conversation_mode':'teacher','response_restriction_level':'off'}),patch.object(app,'llm',model),patch('teacher_agent_chat.teacher_agent_chat.handle',return_value=bridge_result) as handle,patch.object(app,'_chat_core') as ordinary:
        result=asyncio.run(app.chat({'text':'Build an app','defer_audio':True}))
        assert result['agent_task']['id']=='test-id';handle.assert_called_once();ordinary.assert_not_called()


def test_image_request_without_comfyui_starts_the_download_and_names_its_size(tmp_path):
    runtime=runtime_at(tmp_path);bridge=TeacherAgentChat(runtime)
    plan={'already':False,'ok':True,'target':str(tmp_path/'ComfyUI_windows_portable'),
          'bytes':2_054_382_457,'note':'about 2 GB plus a checkpoint'}
    with patch('comfy_tools.available',return_value=False), \
         patch('comfy_tools.install_plan',return_value=plan), \
         patch('comfy_tools.install_start',return_value={'phase':'downloading'}) as start:
        result=bridge.image_request('Draw me a picture of Japan with stunning scenery',{'conversation_mode':'teacher'},Mock(),{})
    assert result is not None
    assert 'setting up ComfyUI' in result['reply']
    assert '2 GB' in result['reply']
    assert result['comfy_install']==plan
    start.assert_called_once()


def test_image_request_when_the_portable_is_there_only_fetches_its_checkpoint(tmp_path):
    runtime=runtime_at(tmp_path);bridge=TeacherAgentChat(runtime)
    plan={'already':False,'partial':True,'ok':True,'target':str(tmp_path),'bytes':2_132_696_762,'note':''}
    with patch('comfy_tools.available',return_value=False), \
         patch('comfy_tools.install_plan',return_value=plan), \
         patch('comfy_tools.install_start',return_value={'phase':'checkpoint'}) as start:
        result=bridge.image_request('Draw me a picture of a fox',{'conversation_mode':'teacher'},Mock(),{})
    assert 'checkpoint' in result['reply']
    assert '2.1 GB' in result['reply']
    start.assert_called_once()


def test_image_request_reports_a_refused_install_instead_of_downloading(tmp_path):
    runtime=runtime_at(tmp_path);bridge=TeacherAgentChat(runtime)
    plan={'already':False,'ok':False,'problems':['Only 3.0 GB is free near C:\\Users\\x; this needs about 12 GB.'],'target':str(tmp_path)}
    with patch('comfy_tools.available',return_value=False), \
         patch('comfy_tools.install_plan',return_value=plan), \
         patch('comfy_tools.install_start') as start:
        result=bridge.image_request('Draw me a picture of a fox',{'conversation_mode':'teacher'},Mock(),{})
    assert 'cannot install' in result['reply']
    assert 'Nothing has run' in result['reply']
    start.assert_not_called()


def test_companion_approval_denies_friend_and_requires_real_pending_task():
    import asyncio,app
    with patch.object(app,'get_settings',return_value={'conversation_mode':'friend'}),patch('teacher_agent_chat.teacher_agent_chat.decide') as decide:
        result=asyncio.run(app.companion_agent_decide('test',{'action':'x','approved':True}))
        assert result.status_code==409;decide.assert_not_called()


def test_install_continues_original_image_once_and_keeps_review(tmp_path):
    runtime=runtime_at(tmp_path)
    bridge=TeacherAgentChat(runtime)
    prompt='Draw me a picture of a fox'
    model=Mock()
    with patch('comfy_tools.available',return_value=False), patch('comfy_tools.install_plan',return_value={'ok':True}), patch('comfy_tools.install_start',return_value={'phase':'checkpoint'}), patch('comfy_tools.install_state',return_value={'phase':'ready'}), patch.object(runtime,'plan') as plan:
        reply=bridge.image_request(prompt,{},model,{})
        identifier=reply['agent_task']['id']
        bridge.jobs[identifier]['thread'].join(3)
        assert runtime.state(identifier)['goal']==prompt
        plan.assert_called_once_with(identifier,model)


def test_phone_cannot_start_a_local_download(tmp_path):
    bridge=TeacherAgentChat(runtime_at(tmp_path))
    with patch('comfy_tools.available',return_value=False), patch('comfy_tools.install_start') as start:
        result=bridge.image_request('Draw me a picture of a fox',{'computer_control_enabled':True,'phone_system_access_enabled':True},Mock(),{'phone':True})
        assert 'Settings' in result['reply']
        start.assert_not_called()


def test_discussion_is_not_an_install_request(tmp_path):
    bridge=TeacherAgentChat(runtime_at(tmp_path))
    with patch('comfy_tools.available',return_value=False), patch('comfy_tools.install_start') as start:
        for text in ('How do I generate an image?', 'Do not draw a picture of a fox'):
            assert bridge.image_request(text,{},Mock(),{}) is None
        start.assert_not_called()
