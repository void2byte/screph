"""No Screph quotas on ordinary turns; owner cancellation remains effective."""
import json
from queue import Queue
from types import SimpleNamespace

from ai_agent.backends.codex.backend import CodexBackend
from ai_agent.chat.answer_stream import AgentAnswerStream
from ai_agent.chat.llm_bridge import run_agent_llm_chat_request
from ai_agent.chat.tool_session import ToolExecution
from llm.core.contracts import LLMInvokeResponse,LLMUsage
from tests.test_ai_agent_request_execution import provider,request


def test_model_can_poll_same_read_past_old_eight_call_limit_and_return_long_answer(provider):
    calls=[];tool_reads=[];answer='Длинный ответ. '*6000
    class Dispatcher:
        catalog=[{'name':'capture.explain_state','title':'Capture state','input_schema':{'type':'object'}}]
        def invoke(self,name,args):
            tool_reads.append((name,args))
            return ToolExecution({'status':'applied','output':{'sequence':len(tool_reads)}})
    def invoke(call):
        calls.append(call)
        assert call.max_tokens is None
        history=json.loads(call.user_prompt)['tool_conversation']
        assert len(history)==len(tool_reads)
        if len(tool_reads)<10:
            choice={'type':'tool','tool':'capture.explain_state','arguments':'{}','answer':''}
        else:
            choice={'type':'answer','tool':'','arguments':'{}','answer':answer}
        return LLMInvokeResponse(json.dumps(choice,ensure_ascii=False),call.profile_id,call.model_id,usage=LLMUsage(2,3,5))
    provider[0].invoke=invoke
    result=run_agent_llm_chat_request(request(),settings_manager=None,tool_dispatcher=Dispatcher())
    assert result.status=='completed' and result.answer==answer
    assert len(tool_reads)==10 and len(calls)==11 and result.usage['llm_calls']==11


def test_structured_answer_stream_does_not_stop_at_old_64k_boundary():
    chunks=[];answer='a'*100_000;stream=AgentAnswerStream(chunks.append,tool_reply=True)
    raw=json.dumps({'type':'answer','tool':'','arguments':'{}','answer':answer})
    for start in range(0,len(raw),8192):stream(raw[start:start+8192])
    assert ''.join(chunks)==answer


def test_codex_ordinary_turn_has_no_600s_deadline_or_4mib_response_cap(monkeypatch):
    import ai_agent.backends.codex.backend as module
    now=[0.0];monkeypatch.setattr(module.time,'monotonic',lambda:now[0])
    class AdvancingQueue(Queue):
        def get(self,*args,**kwargs):
            now[0]+=601
            return super().get(*args,**kwargs)
    events=AdvancingQueue();answer='a'*(4*1024*1024+1)
    common={'threadId':'thread','turnId':'turn'}
    events.put(('item/agentMessage/delta',{**common,'delta':answer}))
    events.put(('item/completed',{**common,'item':{'type':'agentMessage','id':'answer','text':answer}}))
    events.put(('turn/completed',{**common,'turn':{'id':'turn','status':'completed'}}))
    execution=SimpleNamespace(ticket=None,thread_id='thread',turn_id='turn',paused_seconds=0,
                              review_requested=lambda:False,latest_usage={})
    deltas=[]
    result=CodexBackend()._collect(None,SimpleNamespace(running=True),events,
        SimpleNamespace(proposals=()),None,execution,'model',lambda:False,None,deltas.append)
    assert result['status']=='completed' and result['answer']==answer and deltas==[answer]
    assert now[0]>600
