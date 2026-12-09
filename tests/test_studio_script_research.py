import io
import json
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
import studio_server as server
import studio_script_research as r
from studio_resources import maximum_gpu_budget
from studio_review import review_command


SOURCES=[{'id':'R1','title':'Routine questions','url':'https://example.com/story','excerpt':'People compare simple routines.','published_at':'','evidence':'Search snippet only'}]
ANSWER={'summary':'A routine-choice discussion, not proof of results.','findings':[{'observation':'The source discusses routines.','source_ids':['R1']}],
    'angles':[{'idea':'A solo rant about overcomplicated labels.','source_ids':['R1']}],'questions':['Which part feels confusing?'],'avoid':['No invented product efficacy.']}
VIDEO_SOURCE={'id':'youtube_abcdefghijk','title':'Routine question','platform':'youtube',
    'url':'https://www.youtube.com/watch?v=abcdefghijk','views':100_000,
    'metrics_observed_at':'2026-10-29T08:00:00+00:00','metrics_source':'public_platform_metadata'}
VIDEO_RESULT={'kind':'video_patterns','summary':'Observed speech suggests a specific question may create curiosity.',
    'sources':[VIDEO_SOURCE],'source_mode':'verified_viral_videos','rules':[{'rule':'Make the question concrete.',
        'limits':'A hypothesis, not causal proof.','book_ids':['book'],'evidence':[{'video_id':VIDEO_SOURCE['id'],
            'start':1,'end':3,'observation':'The speaker asks a specific question.'}]}],'researched_at':'2026-10-29T08:00:00+00:00'}


class Response(io.BytesIO):status=200


class ResearchTests(unittest.TestCase):
    def test_research_backend_requires_explicit_groq_selection(self):
        self.assertEqual(r.values({'topic':'Topic'})['analysis_backend'],'fast')
        self.assertEqual(r.values({'topic':'Topic','analysis_backend':'groq'})['analysis_backend'],'groq')
        for invalid in ['automatic','nvidia',None,[]]:
            with self.assertRaisesRegex(ValueError,'Muse.*Groq'):
                r.values({'topic':'Topic','analysis_backend':invalid})

    def test_groq_topic_notes_use_only_groq_and_keep_citation_validation(self):
        import studio_script_groq as groq
        brief=r.values({'topic':'skincare','analysis_backend':'groq','research_mode':'topic_notes'})
        with patch.object(groq,'nvidia_token',return_value='groq-TESTSECRET'),\
                patch.object(groq,'complete_stage',return_value=(ANSWER,{'total_tokens':100})) as send,\
                patch.object(r,'nvidia_token',side_effect=AssertionError('Groq research must not read NVIDIA credentials')),\
                patch.object(r.urllib.request,'urlopen',side_effect=AssertionError('No NVIDIA transport')):
            result,usage=r.synthesize(brief,SOURCES)
            self.assertEqual(result['summary'],ANSWER['summary'])
            self.assertEqual(usage['total_tokens'],100)
            self.assertEqual(send.call_args.args[1],groq.MODEL)
            self.assertEqual(send.call_args.args[4],4096)
            self.assertEqual(send.call_args.args[-1],'Research topics')
            self.assertNotIn('groq-TESTSECRET',json.dumps(result))
            send.return_value=(dict(ANSWER,findings=[{'observation':'Invented','source_ids':['R99']}]),{})
            with self.assertRaisesRegex(ValueError,'citations'):
                r.synthesize(brief,SOURCES)

    def test_groq_topic_research_records_actual_provider(self):
        import studio_script_groq as groq
        brief=r.values({'topic':'Topic','analysis_backend':'groq','research_mode':'topic_notes'})
        stages=[];snapshots=[]
        with patch.object(r,'search_sources',return_value=(SOURCES,'news_search',[])),\
                patch.object(groq,'nvidia_token',return_value='groq-test'),\
                patch.object(groq,'complete_stage',return_value=(ANSWER,{})),\
                patch.object(r,'nvidia_token',side_effect=AssertionError('No NVIDIA credential')):
            result=r.research(brief,snapshots.append,stages.append)
        self.assertEqual(result['provider'],'groq')
        self.assertEqual(result['model'],groq.MODEL)
        self.assertEqual(result['analysis_backend'],'groq')
        self.assertIn('Groq',result['method'])
        self.assertNotIn('Muse',' '.join(stages)+result['method'])
        self.assertEqual(snapshots[0]['sources'],SOURCES)

    def test_maximum_budget_reserves_desktop_and_expands_local_context(self):
        self.assertEqual(maximum_gpu_budget(6144),5632)
        self.assertEqual(maximum_gpu_budget(24576),24064)
        self.assertEqual(maximum_gpu_budget(256),0)
        small=review_command(Path('llama-server.exe'),1234,budget_mb=4096)
        large=review_command(Path('llama-server.exe'),1234,budget_mb=5632)
        self.assertEqual(small[small.index('-c')+1],'6144')
        self.assertEqual(large[large.index('-c')+1],'8192')
        self.assertEqual(large[large.index('-b')+1],'128')
        self.assertEqual(large[large.index('-ngl')+1],'all')

    def test_search_has_bounded_snippets_and_no_result_page_fetches(self):
        rss=b'<rss><channel><item><title>Routine discussion</title><link>https://example.com/topic</link><description>'+b'word '*60+b'</description><pubDate>2026-10-01</pubDate></item><item><title>bad</title><link>http://127.0.0.1/private</link><description>hidden</description></item></channel></rss>'
        with patch.object(r.urllib.request,'urlopen') as send:
            send.return_value.__enter__.return_value=Response(rss)
            sources,mode,warnings=r.search_sources(r.values({'topic':'skincare','niche':'skincare'}))
        self.assertEqual(mode,'news_search')
        self.assertEqual(len(sources),1)
        self.assertEqual(len(sources[0]['excerpt'].split()),25)
        self.assertEqual(send.call_count,1)
        self.assertTrue(warnings)

    def test_search_fallback_is_explicitly_historical(self):
        with patch.object(r.urllib.request,'urlopen',side_effect=urllib.error.URLError('blocked')):
            sources,mode,warnings=r.search_sources(r.values({'topic':'arcade','niche':'arcade'}))
        self.assertEqual(mode,'curated_fallback')
        self.assertEqual(len(sources),2)
        self.assertIn('not fresh',warnings[0])

    def test_model_uses_muse_and_never_persists_reasoning_or_credentials(self):
        response={'choices':[{'message':{'content':json.dumps(ANSWER),'reasoning_content':'PRIVATE THOUGHTS'},'finish_reason':'stop'}],'usage':{'total_tokens':100}}
        with patch.object(r,'nvidia_token',return_value='nvapi-TESTSECRET'),patch.object(r.urllib.request,'urlopen') as send:
            send.return_value.__enter__.return_value=Response(json.dumps(response).encode())
            result,usage=r.synthesize(r.values({'topic':'skincare','analysis_backend':'muse'}),SOURCES)
        body=json.loads(send.call_args.args[0].data)
        self.assertEqual(body['model'],'meta/muse-glimmer-30b')
        self.assertEqual(body['max_tokens'],8192)
        self.assertFalse(body['stream'])
        self.assertNotIn('PRIVATE THOUGHTS',json.dumps(result))
        self.assertNotIn('nvapi-TESTSECRET',json.dumps(result))
        self.assertEqual(usage['total_tokens'],100)
        invalid=dict(ANSWER,findings=[{'observation':'invented','source_ids':['R99']}])
        with self.assertRaises(ValueError):r.validate(invalid,SOURCES)

    def test_research_context_is_bounded_verified_cited_and_matches_topic(self):
        brief=r.values({'topic':'Moisturiser','niche':'skincare'})
        state={'status':'completed','brief':brief,'result':VIDEO_RESULT}
        context=r.writing_context(state,brief)
        with self.assertRaisesRegex(ValueError, 'selected writing engine'):
            r.writing_context(state, dict(brief, writer_backend='groq'))
        self.assertIn('never product proof',context['status'])
        self.assertLess(len(json.dumps(context)),1800)
        self.assertEqual(context['sources'][0]['views'],100_000)
        self.assertEqual(context['sources'][0]['url'],VIDEO_SOURCE['url'])
        self.assertEqual(context['rules'][0]['evidence'][0]['video_id'],VIDEO_SOURCE['id'])
        with self.assertRaises(ValueError):r.writing_context(state,dict(brief,topic='Soda'))
        with self.assertRaisesRegex(ValueError,'different language'):r.writing_context(state,dict(brief,language='Hindi'))

    def test_legacy_topic_notes_and_unknown_counts_cannot_inspire_scripts(self):
        brief=r.values({'topic':'Moisturiser','niche':'skincare'})
        for result in [dict(ANSWER,sources=SOURCES,source_mode='news_search'),
                dict(VIDEO_RESULT,sources=[dict(VIDEO_SOURCE,views=None)]),
                dict(VIDEO_RESULT,sources=[dict(VIDEO_SOURCE,views=99_999)]),dict(VIDEO_RESULT,sources=[])]:
            with self.assertRaisesRegex(ValueError,'100,000'):
                r.writing_context({'status':'completed','brief':brief,'result':result},brief)

    def test_research_guidelines_are_bounded_text(self):
        self.assertEqual(r.values({'topic':'Topic','guidelines':'  Keep it practical  '})['guidelines'],'Keep it practical')
        self.assertEqual(len(r.values({'topic':'Topic','guidelines':'x'*2000})['guidelines']),1500)
        with self.assertRaisesRegex(ValueError,'guidelines'):r.values({'topic':'Topic','guidelines':['bad']})

    def test_auto_niche_includes_optional_product_facts(self):
        research=r.values({'topic':'A fun launch video','facts':'Cotton shirt with two pockets'})
        self.assertEqual(research['niche'],'fashion')
        self.assertEqual(research['facts'],'Cotton shirt with two pockets')
        self.assertEqual(r.values({'topic':'A fun launch video'})['facts'],'')
        with self.assertRaisesRegex(ValueError,'product facts'):r.values({'topic':'Topic','facts':['bad']})


class ResearchAPITests(unittest.TestCase):
    def test_config_reports_independent_research_credentials(self):
        import studio_script_groq as groq
        with TestClient(server.app,base_url='http://127.0.0.1:8765') as client,\
                patch('studio_script_nvidia.nvidia_token',return_value=''),patch.object(groq,'ready',return_value=True):
            response=client.get('/api/scripts/research/config')
        self.assertEqual(response.status_code,200,response.text)
        self.assertTrue(response.json()['configured'])
        self.assertTrue(response.json()['groq_configured'])
        self.assertFalse(response.json()['muse_configured'])
        self.assertEqual(response.json()['min_views'],100_000)

    def test_credential_gate_matches_explicit_backend_without_switching(self):
        import studio_script_groq as groq
        with TestClient(server.app,base_url='http://127.0.0.1:8765') as client:
            with patch('studio_script_nvidia.nvidia_token',return_value='nvidia-test'),patch.object(groq,'ready',return_value=False):
                response=client.post('/api/scripts/research',json={'topic':'Topic','analysis_backend':'groq'})
                self.assertEqual(response.status_code,422,response.text)
                self.assertIn('GROQ_API_KEY',response.json()['detail'])
            with patch('studio_script_nvidia.nvidia_token',return_value=''),patch.object(groq,'ready',return_value=True):
                response=client.post('/api/scripts/research',json={'topic':'Topic'})
                self.assertEqual(response.status_code,422,response.text)
                self.assertIn('NVIDIA_API_KEY',response.json()['detail'])

    def test_explicit_groq_video_job_does_not_require_nvidia(self):
        import studio_script_groq as groq
        result=dict(VIDEO_RESULT,model=groq.MODEL,provider='groq',analysis_backend='groq')
        with tempfile.TemporaryDirectory() as folder,patch.object(server,'RESULTS_DIR',Path(folder)),\
                patch.object(server,'_active_job',None),patch.object(groq,'ready',return_value=True),\
                patch('studio_script_nvidia.nvidia_token',side_effect=AssertionError('No NVIDIA credentials')) as nvidia,\
                patch('studio_video_learning.run_video_research',return_value=result) as research:
            with TestClient(server.app,base_url='http://127.0.0.1:8765') as client:
                first=client.post('/api/scripts/research',json={'topic':'Topic','analysis_backend':'groq'})
                self.assertEqual(first.status_code,202,first.text)
                research_id=first.json()['id']
                for _ in range(100):
                    state=client.get('/api/scripts/research/'+research_id).json()
                    if state['status'] in {'completed','failed'}:break
                    time.sleep(.01)
                self.assertEqual(state['status'],'completed',state)
                self.assertEqual(state['brief']['analysis_backend'],'groq')
                self.assertEqual(state['result']['provider'],'groq')
                self.assertEqual(state['result']['sources'][0]['views'],100_000)
                self.assertEqual(research.call_args.args[0]['analysis_backend'],'groq')
        nvidia.assert_not_called()

    def test_remote_topic_research_works_while_gpu_busy_but_is_not_viral_inspiration(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(server,'RESULTS_DIR',Path(folder)),patch.object(server,'_active_job','gpu-job'),patch('studio_script_nvidia.nvidia_token',return_value='nvapi-TESTSECRET'):
            entered=threading.Event();release=threading.Event()
            def research(brief,save_sources,progress):
                save_sources({'sources':SOURCES,'source_mode':'news_search','warnings':[]})
                entered.set();release.wait(3)
                return dict(ANSWER,sources=SOURCES,source_mode='news_search',warnings=[],method='Fixture research')
            with TestClient(server.app,base_url='http://127.0.0.1:8765') as client,patch.object(r,'research',side_effect=research):
                first=client.post('/api/scripts/research',json={'topic':'Moisturiser','niche':'skincare','language':'English','research_mode':'topic_notes'})
                self.assertEqual(first.status_code,202,first.text)
                self.assertTrue(entered.wait(2))
                sid=first.json()['id']
                self.assertEqual(server._active_job,'gpu-job')
                self.assertEqual(client.post('/api/scripts/research',json={'topic':'Other'}).status_code,409)
                release.set()
                for _ in range(100):
                    state=client.get('/api/scripts/research/'+sid).json()
                    if state['status']=='completed':break
                    time.sleep(.01)
                self.assertEqual(state['status'],'completed')
                self.assertNotIn('nvapi-TESTSECRET',json.dumps(state))
                with patch.object(server,'_active_job',None),patch.object(server._executor,'submit'):
                    response=client.post('/api/scripts',json={'brief':{'topic':'Moisturiser','facts':'A moisturiser.','niche':'skincare','writer_backend':'fast','research_id':sid},'mode':'script'})
                    self.assertEqual(response.status_code,422,response.text)
                    self.assertIn('100,000',response.json()['detail'])
                self.assertEqual(client.get('/api/scripts/research/not-valid').status_code,404)

    def test_verified_video_research_is_attached_with_real_source_metadata(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(server,'RESULTS_DIR',Path(folder)),\
                patch.object(server,'_active_job',None),patch('studio_script_nvidia.nvidia_token',return_value='nvapi-TESTSECRET'),\
                patch('studio_video_learning.run_video_research',return_value=VIDEO_RESULT):
            with TestClient(server.app,base_url='http://127.0.0.1:8765') as client:
                first=client.post('/api/scripts/research',json={'topic':'Moisturiser','niche':'skincare','research_mode':'videos'})
                self.assertEqual(first.status_code,202,first.text)
                research_id=first.json()['id']
                for _ in range(100):
                    state=client.get('/api/scripts/research/'+research_id).json()
                    if state['status'] in {'completed','failed'}:break
                    time.sleep(.01)
                self.assertEqual(state['status'],'completed',state)
                with patch.object(server._executor,'submit'):
                    response=client.post('/api/scripts',json={'brief':{'topic':'Moisturiser','facts':'A moisturiser.',
                        'niche':'skincare','writer_backend':'fast','research_id':research_id,'require_viral_research':True},'mode':'hooks'})
                self.assertEqual(response.status_code,202,response.text)
                self.assertEqual(response.json()['brief']['research_context']['sources'][0]['views'],100_000)
                self.assertEqual(response.json()['brief']['research_context']['sources'][0]['url'],VIDEO_SOURCE['url'])

    def test_damaged_saved_research_returns_a_clear_not_found_response(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(server,'RESULTS_DIR',Path(folder)):
            research_id='f'*32;path=Path(folder)/'_research'/research_id;path.mkdir(parents=True)
            (path/'state.json').write_text('[]',encoding='utf-8')
            with TestClient(server.app,base_url='http://127.0.0.1:8765') as client:
                self.assertEqual(client.get('/api/scripts/research/'+research_id).status_code,404)

    def test_temporary_read_locks_preserve_research_state_and_result(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(server,'RESULTS_DIR',Path(folder)):
            research_id='e'*32;path=Path(folder)/'_research'/research_id;path.mkdir(parents=True)
            for name,data in [('state.json',{'id':research_id,'brief':{},'status':'completed','stage':'Ready'}),
                    ('result.json',{'summary':'Saved source notes'}),('sources.json',{'sources':SOURCES})]:
                (path/name).write_text(json.dumps(data),encoding='utf-8')
            original_read=Path.read_text;locked={path/'state.json',path/'result.json',path/'sources.json'}
            def temporarily_locked(target,*args,**kwargs):
                if target in locked:
                    locked.remove(target)
                    raise PermissionError(13,'File is temporarily in use')
                return original_read(target,*args,**kwargs)
            with TestClient(server.app,base_url='http://127.0.0.1:8765') as client,\
                    patch.object(Path,'read_text',temporarily_locked),patch('studio_script_research_routes.time.sleep'):
                response=client.get('/api/scripts/research/'+research_id)
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json()['status'],'completed')
            self.assertEqual(response.json()['result']['summary'],'Saved source notes')
            self.assertEqual(response.json()['source_snapshot']['sources'],SOURCES)

    def test_persistent_read_lock_stops_retrying(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(server,'RESULTS_DIR',Path(folder)):
            research_id='d'*32;path=Path(folder)/'_research'/research_id;path.mkdir(parents=True)
            target=path/'state.json';target.write_text('{}',encoding='utf-8')
            original_read=Path.read_text;attempts=[]
            def persistently_locked(current,*args,**kwargs):
                if current==target:
                    attempts.append(current)
                    raise PermissionError(13,'File remains in use')
                return original_read(current,*args,**kwargs)
            with TestClient(server.app,base_url='http://127.0.0.1:8765') as client,\
                    patch.object(Path,'read_text',persistently_locked),patch('studio_script_research_routes.time.sleep') as pause:
                response=client.get('/api/scripts/research/'+research_id)
            self.assertEqual(response.status_code,404,response.text)
            self.assertGreater(len(attempts),1)
            self.assertLessEqual(len(attempts),5)
            self.assertLessEqual(sum(call.args[0] for call in pause.call_args_list),.1)


if __name__=='__main__':unittest.main()
