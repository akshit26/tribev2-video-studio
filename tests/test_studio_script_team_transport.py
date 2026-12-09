import json
import unittest
from unittest.mock import patch
import httpx
import openai
import studio_script_team as team

class TeamTransportTests(unittest.TestCase):
    def invoke(self, handler, model=team.MODEL, preview=None, effort='high',stream=None):
        real=openai.AsyncOpenAI
        def client(**kwargs):
            self.assertEqual(kwargs['timeout'].read,180)
            self.assertEqual(kwargs['timeout'].connect,180)
            return real(http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),**kwargs)
        with patch('openai.AsyncOpenAI',side_effect=client):
            return team.chat_json('test-key',model,'Return JSON','Test',1200,.7,preview,reasoning_effort=effort,stream=stream)

    def test_all_writing_roles_use_gpt_oss_without_a_gemma_key(self):
        def credential(name):
            self.assertNotEqual(name,'GEMMA_API_KEY')
            return 'gpt-key' if name=='GPT_OSS_API_KEY' else ''
        with patch.object(team,'credential',side_effect=credential),patch.object(team,'chat_json',return_value=({'ok':True},{})) as chat:
            for label in ('Draft 1','Hook options 1','Critique 1','Hook critique 1','Internal critique','Editor and A/B hooks'):
                with self.subTest(label=label):
                    self.assertEqual(team.complete_stage('unused','unused','System','Prompt',1200,.7,None,label),({'ok':True},{}))
                    self.assertEqual(chat.call_args.args[:2],('gpt-key',team.MODEL))
                    if label.startswith('Editor'):
                        self.assertEqual(chat.call_args.kwargs['reasoning_effort'],'low')
                        self.assertIs(chat.call_args.kwargs['stream'],False)
                    else:
                        self.assertNotIn('stream',chat.call_args.kwargs)

    def test_archived_voice_edit_uses_the_same_gpt_oss_connection(self):
        result={'scenes':[]};request={'brief':{}}
        with patch.object(team,'nvidia_token',return_value='gpt-key'),patch('studio_script_nvidia.voice_edit',return_value=(result,None)) as edit:
            self.assertEqual(team.voice_edit('unused',result,request),(result,None))
        edit.assert_called_once_with('gpt-key',result,request,model_override=team.MODEL,completion_override=team.chat_json)

    def test_short_drafts_keep_balanced_reasoning_and_reviewers_keep_full_effort(self):
        with patch.object(team,'credential',return_value=''):
            self.assertEqual(team.draft_reasoning_effort(2500,'Draft 1'),'medium')
            self.assertEqual(team.draft_reasoning_effort(12000,'Draft 1'),'high')
            self.assertEqual(team.draft_reasoning_effort(1400,'Critique 1'),'high')
            self.assertEqual(team.draft_reasoning_effort(3500,'Editor and A/B hooks'),'medium')
            self.assertEqual(team.draft_reasoning_effort(14000,'Editor and A/B hooks'),'high')
            self.assertEqual(team.draft_reasoning_effort(3500,'Editor and A/B hooks',model=team.MODEL),'low')
            self.assertEqual(team.draft_reasoning_effort(14000,'Editor and A/B hooks',model=team.MODEL),'low')
        with patch.object(team,'credential',return_value='high'):
            self.assertEqual(team.draft_reasoning_effort(2500,'Draft 1'),'high')
            self.assertEqual(team.draft_reasoning_effort(3500,'Editor and A/B hooks',model=team.MODEL),'high')
        with patch.object(team,'credential',return_value='medium'):
            self.assertEqual(team.draft_reasoning_effort(3500,'Editor and A/B hooks',model=team.MODEL),'medium')
        seen=[]
        def handler(request):
            seen.append(json.loads(request.content))
            return httpx.Response(200,json={'choices':[{'index':0,'message':{'role':'assistant','content':'{"ok":true}'},'finish_reason':'stop'}]})
        self.invoke(handler,model='nvidia/nemotron-3.5-super-vl-120b-a12b',effort='medium')
        self.assertEqual(seen[0]['reasoning_effort'],'medium')
        self.assertTrue(seen[0]['chat_template_kwargs']['enable_thinking'])

    def test_gpt_oss_editor_can_return_buffered_json_with_low_reasoning(self):
        seen=[]
        def handler(request):
            body=json.loads(request.content);seen.append(body)
            if body['stream'] or body.get('reasoning_effort')!='low':return httpx.Response(422,json={})
            return httpx.Response(200,json={'choices':[{'index':0,'message':{'role':'assistant','content':'{"script_body":"Edited body."}','reasoning_content':'PRIVATE'},'finish_reason':'stop'}]})
        previews=[]
        self.assertEqual(self.invoke(handler,effort='low',stream=False,preview=previews.append)[0],{'script_body':'Edited body.'})
        self.assertEqual(len(seen),1)
        self.assertEqual(seen[0]['max_tokens'],4096)
        self.assertNotIn('PRIVATE',str(previews))

    def test_actual_fast_editor_keeps_supported_reasoning_and_streaming(self):
        import studio_script_fast as fast
        seen=[];real=openai.AsyncOpenAI
        def handler(request):
            body=json.loads(request.content);seen.append(body)
            expected='low' if body['model']==team.MODEL else 'medium'
            if body.get('reasoning_effort')!=expected:return httpx.Response(422,json={})
            return httpx.Response(200,json={'choices':[{'index':0,'message':{'role':'assistant','content':'{"script_body":"Edited body."}'},'finish_reason':'stop'}]})
        def client(**kwargs):return real(http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),**kwargs)
        def credential(name):return 'test-key' if name=='GPT_OSS_API_KEY' else ''
        with patch.object(team,'credential',side_effect=credential),patch('openai.AsyncOpenAI',side_effect=client):
            for provider in (team,fast):
                self.assertEqual(provider.complete_stage('test-key',provider.MODEL,'System','Prompt',3500,.7,None,'Editor and A/B hooks')[0],{'script_body':'Edited body.'})
        self.assertEqual([body['model'] for body in seen],[team.MODEL,fast.MODEL])
        self.assertEqual([body['reasoning_effort'] for body in seen],['low','medium'])
        self.assertEqual([body['stream'] for body in seen],[False,True])

    def test_sdk_final_content_only_and_high_reasoning(self):
        seen=[];previews=[]
        def handler(request):
            seen.append(json.loads(request.content))
            return httpx.Response(200,json={'id':'test','object':'chat.completion','created':0,'model':team.MODEL,'choices':[{'index':0,'message':{'role':'assistant','content':'{"ok":true}','reasoning_content':'PRIVATE'},'finish_reason':'stop'}],'usage':{'prompt_tokens':5,'completion_tokens':5,'total_tokens':10}})
        result,usage=self.invoke(handler,preview=previews.append)
        self.assertEqual(result,{'ok':True});self.assertEqual(usage['total_tokens'],10)
        self.assertNotIn('PRIVATE',str(previews));self.assertTrue(seen[0]['stream'])
        self.assertEqual(seen[0]['reasoning_effort'],'high');self.assertEqual(seen[0]['temperature'],.7)
        self.assertEqual(seen[0]['max_tokens'],4096)

    def test_gpt_oss_short_and_long_stages_respect_endpoint_limit(self):
        seen=[];real=openai.AsyncOpenAI
        def handler(request):
            body=json.loads(request.content);seen.append(body)
            # NVIDIA documents max_tokens in [1,4096] for GPT-OSS 20B.
            if not 1<=body['max_tokens']<=4096:return httpx.Response(422,json={})
            return httpx.Response(200,json={'choices':[{'index':0,'message':{'role':'assistant','content':'{"ok":true}'},'finish_reason':'stop'}]})
        def client(**kwargs):return real(http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),**kwargs)
        with patch('openai.AsyncOpenAI',side_effect=client):
            for budget in (1200,2500,12000):
                self.assertEqual(team.chat_json('test-key',team.MODEL,'Return JSON','Test',budget,.7,reasoning_effort='medium')[0],{'ok':True})
        self.assertEqual([body['max_tokens'] for body in seen],[4096]*3)
        self.assertTrue(all(body['reasoning_effort']=='medium' for body in seen))

    def test_nemotron_role_budgets_preserve_draft_and_scoring_capacity(self):
        seen=[];real=openai.AsyncOpenAI
        def handler(request):
            seen.append(json.loads(request.content))
            return httpx.Response(200,json={'choices':[{'index':0,'message':{'role':'assistant','content':'{"ok":true}'},'finish_reason':'stop'}]})
        def client(**kwargs):return real(http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),**kwargs)
        with patch('openai.AsyncOpenAI',side_effect=client):
            for budget in (1400,2500,12000):
                team.chat_json('test-key','nvidia/nemotron-3.5-super-vl-120b-a12b','Return final_script JSON','Format draft',budget,.7)
        self.assertTrue(all(body['response_format']=={'type':'json_object'} for body in seen))
        self.assertEqual([body['max_tokens'] for body in seen],[32768,32768,32768])
        self.assertEqual(seen[1]['reasoning_effort'],'high')
        for body in seen:
            self.assertEqual(body['chat_template_kwargs'],{'enable_thinking':True})
            self.assertEqual(body['reasoning_effort'],'high')

    def test_timeout_is_specific_and_not_retried(self):
        calls=[]
        def handler(request):calls.append(request);raise httpx.ReadTimeout('private endpoint detail')
        with self.assertRaisesRegex(team.HostedWriterError,'within 180 seconds'):self.invoke(handler)
        self.assertEqual(len(calls),1)

    def test_ultra_keeps_reasoning_enabled(self):
        seen=[]
        def handler(request):
            seen.append(json.loads(request.content))
            return httpx.Response(200,json={'choices':[{'index':0,'message':{'role':'assistant','content':'{"ok":true}'},'finish_reason':'stop'}]})
        self.assertEqual(self.invoke(handler,model='nvidia/nemotron-3-ultra-550b-a55b')[0],{'ok':True})
        self.assertEqual(seen[0]['reasoning_effort'],'high')
        self.assertEqual(seen[0]['chat_template_kwargs'],{'enable_thinking':True})

    def test_connection_drop_retries_once_with_fresh_client(self):
        calls=[]
        def handler(request):
            calls.append(request)
            if len(calls)==1:
                raise httpx.ConnectError('Temporary connection interruption')
            return httpx.Response(200,json={'choices':[{'index':0,'message':{'role':'assistant','content':'{"ok":true}'},'finish_reason':'stop'}]})
        self.assertEqual(self.invoke(handler)[0],{'ok':True})
        self.assertEqual(len(calls),2)
        self.assertEqual([json.loads(request.content)['stream'] for request in calls],[True,False])

    def test_repeated_connection_failure_is_bounded(self):
        calls=[]
        def handler(request):
            calls.append(request)
            raise httpx.ConnectError('private diagnostic')
        with self.assertRaisesRegex(team.HostedWriterError,'could not connect'):
            self.invoke(handler)
        self.assertEqual(len(calls),2)

    def test_transient_service_error_recovers_with_one_fresh_client(self):
        seen=[];notices=[]
        def handler(request):
            seen.append(request)
            if len(seen)==1:return httpx.Response(500,json={'error':{'message':'private provider details'}})
            return httpx.Response(200,json={'choices':[{'index':0,'message':{'role':'assistant','content':'{"ok":true}'},'finish_reason':'stop'}]})
        def preview(content):pass
        preview.status=notices.append
        self.assertEqual(self.invoke(handler,preview=preview)[0],{'ok':True})
        self.assertEqual(len(seen),2)
        self.assertTrue(any('HTTP 500' in notice for notice in notices))
        self.assertNotIn('private provider details',str(notices))

    def test_service_retry_and_connection_retry_share_one_allowance(self):
        seen=[]
        def handler(request):
            seen.append(request)
            if len(seen)==1:return httpx.Response(502,json={})
            raise httpx.ConnectError('Still unavailable')
        with self.assertRaisesRegex(team.HostedWriterError,'could not connect'):
            self.invoke(handler)
        self.assertEqual(len(seen),2)

    def test_buffered_request_emits_waiting_progress_without_private_reasoning(self):
        import asyncio
        notices=[]
        async def handler(request):
            await asyncio.sleep(.04)
            return httpx.Response(200,json={'choices':[{'index':0,'message':{'role':'assistant','content':'{"ok":true}','reasoning_content':'PRIVATE'},'finish_reason':'stop'}]})
        def preview(content):pass
        preview.status=notices.append
        with patch.object(team,'HEARTBEAT_SECONDS',.01):
            self.assertEqual(self.invoke(handler,preview=preview)[0],{'ok':True})
        self.assertTrue(any('Waiting for NVIDIA output' in notice for notice in notices))
        self.assertNotIn('PRIVATE',str(notices))

    def test_streaming_collects_only_final_answer_and_usage(self):
        previews=[]
        chunks=[{'choices':[{'index':0,'delta':{'reasoning_content':'PRIVATE'}}]},
                {'choices':[{'index':0,'delta':{'content':'{"ok":'}}]},
                {'choices':[{'index':0,'delta':{'content':'true}'},'finish_reason':'stop'}]},
                {'choices':[],'usage':{'prompt_tokens':3,'completion_tokens':5,'total_tokens':8}}]
        def handler(request):
            self.assertTrue(json.loads(request.content)['stream'])
            body=''.join('data: '+json.dumps(chunk)+'\n\n' for chunk in chunks)+'data: [DONE]\n\n'
            return httpx.Response(200,headers={'content-type':'text/event-stream'},content=body)
        result,usage=self.invoke(handler,preview=previews.append)
        self.assertEqual(result,{'ok':True})
        self.assertEqual(usage['total_tokens'],8)
        self.assertNotIn('PRIVATE',str(previews))

    def test_incomplete_stream_retries_once_without_approving_partial_json(self):
        calls=[]
        def handler(request):
            calls.append(request)
            chunk={'choices':[{'index':0,'delta':{'content':'{"ok":true}'}}]}
            if len(calls)==2:chunk['choices'][0]['finish_reason']='stop'
            return httpx.Response(200,headers={'content-type':'text/event-stream'},content='data: '+json.dumps(chunk)+'\n\n')
        self.assertEqual(self.invoke(handler)[0],{'ok':True})
        self.assertEqual(len(calls),2)

    def test_interrupted_raw_stream_is_retried_but_read_timeout_is_not(self):
        for error,expected_calls,expected in ((httpx.ReadError,2,'could not connect'),
                (httpx.RemoteProtocolError,2,'could not connect'),
                (httpx.ReadTimeout,1,'within 180 seconds')):
            with self.subTest(error=error.__name__):
                calls=[]
                class InterruptedStream(httpx.AsyncByteStream):
                    async def __aiter__(self):
                        yield b'data: {"choices":[{"index":0,"delta":{"content":"{}"}}]}\n\n'
                        raise error('private transport details')
                def handler(request):
                    calls.append(request)
                    return httpx.Response(200,headers={'content-type':'text/event-stream'},stream=InterruptedStream())
                with self.assertRaisesRegex(team.HostedWriterError,expected) as caught:
                    self.invoke(handler)
                self.assertEqual(len(calls),expected_calls)
                self.assertNotIn('private transport details',str(caught.exception))

    def test_raw_protocol_interruption_recovers_with_fresh_connection(self):
        calls=[]
        class InterruptedStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'data: {"choices":[{"index":0,"delta":{"reasoning_content":"PRIVATE"}}]}\n\n'
                raise httpx.RemoteProtocolError('Server disconnected')
        def handler(request):
            calls.append(request)
            if len(calls)==1:
                return httpx.Response(200,headers={'content-type':'text/event-stream'},stream=InterruptedStream())
            return httpx.Response(200,json={'choices':[{'index':0,'message':{'role':'assistant','content':'{"ok":true}'},'finish_reason':'stop'}]})
        previews=[]
        self.assertEqual(self.invoke(handler,preview=previews.append)[0],{'ok':True})
        self.assertEqual(len(calls),2)
        self.assertEqual([json.loads(request.content)['stream'] for request in calls],[True,False])
        self.assertNotIn('PRIVATE',str(previews))

    def test_tagged_reasoning_inside_content_never_reaches_stream_preview(self):
        previews=[]
        chunks=[{'choices':[{'index':0,'delta':{'content':'<|channel>analysisPRIVATE {"final_script":"secret"}'}}]},
                {'choices':[{'index':0,'delta':{'content':'<channel|>{"ok":true}'},'finish_reason':'stop'}]}]
        def handler(request):
            return httpx.Response(200,headers={'content-type':'text/event-stream'},content=''.join('data: '+json.dumps(c)+'\n\n' for c in chunks))
        self.assertEqual(self.invoke(handler,preview=previews.append)[0],{'ok':True})
        self.assertTrue(previews)
        self.assertNotIn('PRIVATE',str(previews))
        self.assertNotIn('secret',str(previews))

    def test_fragmented_private_channel_markers_never_reach_preview(self):
        for channel in ('analysis','thought'):
            with self.subTest(channel=channel):
                previews=[]
                pieces=['<|cha','nnel>'+channel+'PRIVATE', '<channel|>{"ok":true}']
                chunks=[{'choices':[{'index':0,'delta':{'content':piece}}]} for piece in pieces]
                chunks[-1]['choices'][0]['finish_reason']='stop'
                def handler(request):
                    return httpx.Response(200,headers={'content-type':'text/event-stream'},content=''.join('data: '+json.dumps(chunk)+'\n\n' for chunk in chunks))
                self.assertEqual(self.invoke(handler,preview=previews.append)[0],{'ok':True})
                self.assertTrue(previews)
                self.assertTrue(all(preview=='{"ok":true}' for preview in previews))

    def test_truncated_completion_cannot_be_saved_as_valid(self):
        def handler(request):return httpx.Response(200,json={'choices':[{'index':0,'message':{'role':'assistant','content':'{}'},'finish_reason':'length'}]})
        with self.assertRaisesRegex(ValueError,'4,096 tokens including reasoning'):self.invoke(handler)

    def test_gemma_enables_thinking_and_status_failure_has_no_retry(self):
        seen=[]
        def handler(request):seen.append(json.loads(request.content));return httpx.Response(429,json={'error':{'message':'private provider message'}})
        with self.assertRaisesRegex(team.HostedWriterError,'HTTP 429'):self.invoke(handler,team.GEMMA)
        self.assertEqual(len(seen),1);self.assertEqual(seen[0]['chat_template_kwargs'],{'enable_thinking':True})
        self.assertEqual([m['role'] for m in seen[0]['messages']],['user'])
        self.assertEqual(seen[0]['max_tokens'],16384)
        self.assertEqual(seen[0]['temperature'],.5)
        self.assertEqual(seen[0]['seed'],0)

    def test_reasoning_tags_are_discarded_before_final_json(self):
        previews=[]
        def handler(request):return httpx.Response(200,json={'choices':[{'index':0,'message':{'role':'assistant','content':'<|channel>thoughtPRIVATE {"wrong":true}<channel|>{"ok":true}'},'finish_reason':'stop'}]})
        result,_=self.invoke(handler,team.GEMMA,previews.append)
        self.assertEqual(result,{'ok':True});self.assertNotIn('PRIVATE',str(previews))

    def test_pending_request_is_polled_without_resubmitting(self):
        from unittest.mock import AsyncMock
        identifier='42c8dc9c-eace-4d89-949f-c330a7d2d08b';calls=[]
        def handler(request):
            calls.append(request)
            self.assertEqual(request.headers['NVCF-POLL-SECONDS'],'180')
            return httpx.Response(202,json={'requestId':identifier})
        result={'id':'queued-result','object':'chat.completion','created':0,'model':team.MODEL,'choices':[{'index':0,'message':{'role':'assistant','content':'{"ok":true}'},'finish_reason':'stop'}]}
        with patch('studio_gemma_video.poll_result',new_callable=AsyncMock,return_value=result) as poll:
            self.assertEqual(self.invoke(handler)[0],{'ok':True})
        poll.assert_awaited_once_with('test-key',identifier);self.assertEqual(len(calls),1)

    def test_queued_request_is_not_parsed_as_corrupt_json(self):
        def handler(request):return httpx.Response(202,json={'requestId':'test'})
        with self.assertRaisesRegex(team.HostedWriterError,'queued or incomplete'):self.invoke(handler)

    def test_llama_and_nemotron_requests_stream(self):
        def handler(request):
            self.assertTrue(json.loads(request.content)['stream'])
            return httpx.Response(200,json={'choices':[{'index':0,'message':{'role':'assistant','content':'{"ok":true}'},'finish_reason':'stop'}]})
        for model in ('meta/llama-3.3-70b-instruct','nvidia/nemotron-3.5-super-vl-120b-a12b'):
            self.assertEqual(self.invoke(handler,model=model)[0],{'ok':True})

    def test_non_retryable_gateway_status_is_not_resubmitted(self):
        for code in (401,403,429,503,504):
            calls=[]
            def handler(request):calls.append(request);return httpx.Response(code,json={})
            with self.assertRaises(team.HostedWriterError):self.invoke(handler)
            self.assertEqual(len(calls),1)

class CompactHookTests(unittest.TestCase):
    def test_prompt_keeps_facts_language_and_does_not_replace_repairs(self):
        from studio_script_writer import brief_values
        request={'brief':brief_values({'topic':'Notebook','facts':'80 blank pages.','language':'Hindi','writer_backend':'team'})}
        compact=team.prepare_prompt('Repeated instructions'*500,'Hook options 1',request)
        self.assertIn('80 blank pages.',compact);self.assertIn('Hindi',compact)
        self.assertLess(len(compact),5000)
        self.assertEqual(team.prepare_prompt('Repair exactly one word','Hook options 1 repair',request),'Repair exactly one word')
