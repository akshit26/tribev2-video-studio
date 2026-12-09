"""Mistral endpoint contract, research selection, and locked-hook compatibility."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
import openai

import studio_script_mistral as mistral
import studio_script_writer as writer


class MistralTests(unittest.TestCase):
    def test_sdk_cutoff_recovery_never_exposes_or_accepts_incomplete_content(self):
        real=openai.AsyncOpenAI;seen=[];previews=[]
        def handler(request):
            seen.append(json.loads(request.content))
            if len(seen)==1:
                return httpx.Response(200,json={'choices':[{'index':0,'message':{'role':'assistant',
                    'content':'{"hooks": ["INCOMPLETE','reasoning_content':'PRIVATE'},'finish_reason':'length'}]})
            return httpx.Response(200,json={'choices':[{'index':0,'message':{'role':'assistant',
                'content':'{"hooks": []}'},'finish_reason':'stop'}]})
        def client(**kwargs):return real(http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),**kwargs)
        with patch('openai.AsyncOpenAI',side_effect=client),patch.object(mistral,'credential',return_value=''):
            result,_=mistral.complete_stage('test',mistral.MODEL,'Return JSON','Four hooks',1400,.7,previews.append,'Hook options 1')
        self.assertEqual([body['max_tokens'] for body in seen],[8192,16384])
        self.assertEqual(result,{'hooks':[]})
        self.assertNotIn('PRIVATE',str(previews))
        self.assertNotIn('INCOMPLETE',str(previews))

    def test_editor_has_16k_room_without_shortening_the_requested_script(self):
        with patch('studio_script_team.chat_json',return_value=({'script_body':'Complete body.'},{})) as chat,\
                patch.object(mistral,'credential',return_value=''):
            mistral.complete_stage('test',mistral.MODEL,'System','Keep 140-170 words',3500,.7,None,'Editor and A/B hooks')
        from studio_script_team import completion_budget
        self.assertEqual(completion_budget(mistral.MODEL,chat.call_args.args[4]),16384)
        self.assertIn('140-170',chat.call_args.args[3])
        self.assertEqual(chat.call_args.kwargs['reasoning_effort'],'low')

    def test_cutoff_recovers_once_with_more_capacity_and_only_public_output(self):
        from studio_script_hf import OutputLimitError
        from studio_script_team import completion_budget
        statuses=[]
        def preview(value):pass
        preview.status=statuses.append
        with patch('studio_script_team.chat_json',side_effect=[OutputLimitError('Cut off'),({'hooks':[]},{'total_tokens':42})]) as chat,\
                patch.object(mistral,'credential',return_value=''):
            result,usage=mistral.complete_stage('test',mistral.MODEL,'System','Same brief and hook',1400,.7,preview,'Hook options 1')
        self.assertEqual(chat.call_count,2)
        self.assertEqual([completion_budget(mistral.MODEL,c.args[4]) for c in chat.call_args_list],[8192,16384])
        self.assertEqual(chat.call_args_list[0].args[2:4],chat.call_args_list[1].args[2:4])
        self.assertEqual(result,{'hooks':[]})
        self.assertEqual(usage['output_limit_retries'],1)
        self.assertTrue(statuses)

    def test_recovery_is_bounded_and_does_not_retry_provider_or_quota_errors(self):
        from studio_script_hf import OutputLimitError,HostedWriterError
        for error,calls,label in [(OutputLimitError('Cut off'),2,'Draft 1'),
                                  (OutputLimitError('Cut off'),1,'Editor and A/B hooks'),
                                  (HostedWriterError('HTTP 429'),1,'Draft 1')]:
            with self.subTest(label=label,error=type(error).__name__),\
                    patch('studio_script_team.chat_json',side_effect=error) as chat,\
                    patch.object(mistral,'credential',return_value=''):
                with self.assertRaises(type(error)):
                    mistral.complete_stage('test',mistral.MODEL,'System','Prompt',3500,.7,None,label)
                self.assertEqual(chat.call_count,calls)

    def test_specific_credentials_and_enabled_reasoning(self):
        with patch.object(mistral,'credential',side_effect=lambda name:'test-key' if name=='MISTRAL_API_KEY' else ''):
            self.assertTrue(mistral.ready())
            self.assertEqual(mistral.nvidia_token(),'test-key')
            self.assertEqual(mistral.draft_reasoning_effort(2500,'Draft 1'),'low')
            self.assertEqual(mistral.draft_reasoning_effort(1800,'Internal critique'),'low')
            self.assertEqual(mistral.draft_reasoning_effort(3500,'Editor and A/B hooks'),'low')
            self.assertEqual(mistral.draft_reasoning_effort(6000,'Video mechanism analysis'),'medium')
        with patch.object(mistral,'credential',return_value='high'):
            self.assertEqual(mistral.draft_reasoning_effort(2500,'Draft 1'),'high')
        with patch.object(mistral,'credential',return_value='none'):
            with self.assertRaises(ValueError):mistral.draft_reasoning_effort(2500,'Draft 1')
        with patch.object(mistral,'credential',return_value=''):
            with self.assertRaisesRegex(ValueError,'MISTRAL_API_KEY'):mistral.validate_configuration({})

    def test_sdk_uses_mistral_model_budget_and_public_json(self):
        real=openai.AsyncOpenAI;seen=[];previews=[]
        def handler(request):
            body=json.loads(request.content);seen.append(body)
            self.assertEqual(request.url.host,'integrate.api.nvidia.com')
            self.assertEqual(request.headers['Authorization'],'Bearer test-mistral')
            return httpx.Response(200,json={'choices':[{'index':0,'message':{'role':'assistant',
                'content':'{"final_script":"Public script."}','reasoning_content':'PRIVATE'},'finish_reason':'stop'}]})
        def client(**kwargs):return real(http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),**kwargs)
        with patch('openai.AsyncOpenAI',side_effect=client),patch.object(mistral,'credential',return_value=''):
            result,_=mistral.complete_stage('test-mistral',mistral.MODEL,'Return JSON','Write a script',2500,.5,previews.append,'Draft 1')
        self.assertEqual(result,{'final_script':'Public script.'})
        self.assertEqual(seen[0]['model'],mistral.MODEL)
        self.assertEqual(seen[0]['reasoning_effort'],'low')
        self.assertEqual(seen[0]['max_tokens'],8192)
        self.assertFalse(seen[0]['stream'])
        self.assertNotIn('PRIVATE',str(previews))

    def test_configuration_prefers_mistral_only_with_its_key(self):
        from studio_script_hf import configuration,validate_configuration
        with patch('studio_script_fast.ready',return_value=False),patch.object(mistral,'ready',return_value=True),patch('studio_script_groq.ready',return_value=True):
            config=configuration()
        self.assertEqual(config['default_backend'],'mistral')
        self.assertTrue(config['mistral_configured'])
        self.assertEqual(config['mistral_model'],mistral.MODEL)
        self.assertNotIn('MISTRAL_API_KEY',json.dumps(config))
        brief=writer.brief_values({'topic':'Notebook','writer_backend':'mistral'})
        with patch.object(mistral,'ready',return_value=False):
            with self.assertRaisesRegex(ValueError,'MISTRAL_API_KEY'):validate_configuration(brief)

    def test_complete_pipeline_retains_exact_hook(self):
        from actor_critic_fixtures import SCRIPT,BODY,CRITIQUE
        from studio_script_hf import run_hf_writer
        brief=writer.brief_values({'topic':'Reusable shower hair catcher','content_duration':'short',
            'facts':'Silicone insert sits over the shower drain and catches loose hair. Lift it, remove collected hair, rinse and reuse.',
            'writer_backend':'mistral'})
        hook={'spoken':'If drain hair makes you gag, watch this.','angle':'Drain moment','concept':'Catch loose hair.','payoff':'Remove hair and reuse.'}
        answers=iter([{'final_script':SCRIPT},CRITIQUE,{'script_body':BODY}])
        with tempfile.TemporaryDirectory() as temporary,patch.object(mistral,'ready',return_value=True),\
                patch.object(mistral,'nvidia_token',return_value='test-mistral'),\
                patch.object(mistral,'complete_stage',side_effect=lambda *args:(next(answers),{})):
            out=Path(temporary)
            request={'brief':brief,'mode':'script','selected_hook':hook}
            (out/'review_input.json').write_text(json.dumps({'script_request':request}))
            mistral.run_mistral_writer(out,request,lambda *args:None)
            result=json.loads((out/'script_result.json').read_text())
        self.assertTrue(result['approved'],result['best']['assessment']['blockers'])
        self.assertEqual(result['selected_hook'],hook)
        self.assertFalse(writer.locked_hook_issues(result['final_script'],hook))
        self.assertEqual(result['pipeline']['draft_model'],mistral.MODEL)

    def test_research_selects_mistral_and_preserves_citations(self):
        from studio_script_research import values,analysis_details
        from studio_video_learning import analyze_mechanisms,METRICS_SOURCE
        from studio_script_writer import library
        brief=values({'topic':'Notebook','analysis_backend':'mistral'})
        self.assertEqual(analysis_details(brief)['model'],mistral.MODEL)
        video={'id':'V1','url':'https://www.youtube.com/watch?v=abcdefghijk','platform':'youtube',
            'title':'Reference','views':100000,'metrics_observed_at':'2026-10-29T10:00:00+00:00',
            'metrics_source':METRICS_SOURCE,'duration':30,
            'transcript':{'language':'en','segments':[{'start':0,'end':3,'text':'An observed source statement.'}]}}
        book=next(row['id'] for row in library()['cards'] if row['kind']=='book')
        response={'summary':'One conditional observation.','rules':[{'rule':'Open with a concrete moment.',
            'explanation':'A possible mechanism.','limits':'No causal performance claim.','book_ids':[book],
            'evidence':[{'video_id':'V1','start':0,'end':2,'observation':'A supplied speech event.'}]}]}
        with patch.object(mistral,'nvidia_token',return_value='test-key'),\
                patch.object(mistral,'complete_stage',return_value=(response,{})) as call,\
                patch('studio_script_team.chat_json',side_effect=AssertionError('No Muse fallback')):
            result=analyze_mechanisms(brief,[video])
        self.assertEqual(result['model'],mistral.MODEL)
        self.assertEqual(result['analysis_backend'],'mistral')
        self.assertEqual(call.call_args.args[1],mistral.MODEL)
        self.assertEqual(result['rules'][0]['evidence'][0]['video_id'],'V1')

    def test_natural_capture_action_is_not_a_missing_cta(self):
        brief={'cta':'','creator_experience':'','creative_notes':''}
        self.assertEqual(writer.creator_closing_issues('A thought. Catch it now, it stays.',brief),[])
        self.assertEqual(writer.creator_closing_issues('A thought. Write it down before the door closes.',brief),[])
        self.assertTrue(writer.creator_closing_issues('A thought. Tomorrow is another day.',brief))


if __name__=='__main__':unittest.main()
