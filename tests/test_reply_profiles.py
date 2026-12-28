import contextvars
from llm import _reply_profile, reply_profile, spoken_budget


def test_profile_only_shortens_simple_greetings():
    assert reply_profile("Hello, explain why the design failed") == "deep"
    assert reply_profile("Hello Sakura!") == "quick"
    assert reply_profile("hello where is my file") == "normal"
    assert reply_profile("詳しく教えて") == "deep"
    assert reply_profile("नमस्ते") == "quick"


def test_profile_is_request_local():
    token = _reply_profile.set("quick")
    try:
        assert spoken_budget(192) == 80
        assert contextvars.Context().run(spoken_budget, 192) == 192
        _reply_profile.set("deep")
        assert spoken_budget(192) == 512
    finally:
        _reply_profile.reset(token)
    assert spoken_budget(192) == 192


def test_gemini_profile_changes_request_without_affecting_plans(tmp_path):
    from unittest.mock import Mock, patch
    from llm import LLM
    model = LLM(tmp_path / 'memory.json')
    model.gemini_model = 'gemini-2.5-flash'
    model.gemini_api_key = 'synthetic-key'
    response = Mock(status_code=200, ok=True, headers={})
    response.json.return_value = {'candidates':[{'content':{'parts':[{'text':'Here is the answer.'}]}}]}
    def config(profile, planning=False):
        token = _reply_profile.set(profile)
        try:
            with patch('llm.requests.post', return_value=response) as post:
                model._request_gemini([{'role':'user','content':'example'}], planning=planning)
                return post.call_args.kwargs['json']['generationConfig']
        finally:
            _reply_profile.reset(token)
    assert config('quick')['maxOutputTokens'] == 256
    assert 'thinkingConfig' not in config('deep')
    assert config('quick', True)['maxOutputTokens'] == 8192
