import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import studio_script_team as team
import studio_video_learning as learning
from studio_script_research import values


def viral_source(video_id='abcdefghijk',views=100_000,**extra):
    return dict({'id':'youtube_'+video_id,'platform':'youtube','url':'https://www.youtube.com/watch?v='+video_id,
        'title':'A reference question','duration':30,'views':views,'metrics_source':learning.METRICS_SOURCE,
        'metrics_observed_at':'2026-10-29T08:00:00+00:00'},**extra)

class VideoLearningTests(unittest.TestCase):
    def test_api_only_mode_uses_cached_cpu_asr_and_preserves_detected_confidence(self):
        server=SimpleNamespace(get_system_info=lambda:{'cuda_ready':False,'gpu':{'available':False},'default_budget_mb':4096})
        transcript={'language':'ta','language_probability':.42,'model':'local/faster-whisper-small',
                    'segments':[dict(start=.2,end=2,text='Actual recognized speech.')],'device':'cpu'}
        with tempfile.TemporaryDirectory() as temporary:
            folder=Path(temporary)
            def cpu_worker(command,**kwargs):
                self.assertIn("language=None",command[2])
                self.assertIn('local_files_only=True',command[2])
                self.assertEqual(kwargs['timeout'],180)
                Path(command[-1]).write_text(json.dumps(transcript),encoding='utf-8')
            with patch('pathlib.Path.is_file',return_value=True),patch('studio_resources.require_memory'),\
                    patch('studio_pipeline.stage_pause') as gpu_pause,patch('studio_pipeline._run_worker') as gpu,\
                    patch('studio_av_signals.extract_audio',return_value=folder/'audio.wav') as decode,\
                    patch('subprocess.run',side_effect=cpu_worker):
                result=learning.transcribe(viral_source(),folder,server,lambda stage:None,local_path=folder/'reference.mp4')
        gpu.assert_not_called();gpu_pause.assert_not_called();decode.assert_called_once()
        self.assertEqual(result['language'],'ta')
        self.assertEqual(result['language_probability'],.42)
        self.assertEqual(result['segments'],transcript['segments'])
        self.assertEqual(result['peak_gpu_mb'],0)

    def test_cpu_asr_requires_a_cached_model_without_downloading(self):
        server=SimpleNamespace(get_system_info=lambda:{'cuda_ready':False})
        with tempfile.TemporaryDirectory() as temporary,patch('pathlib.Path.is_file',return_value=False),\
                patch('subprocess.run') as worker,patch('studio_av_signals.extract_audio') as decode:
            with self.assertRaisesRegex(ValueError,'already-cached'):
                learning.transcribe(viral_source(),Path(temporary),server,lambda stage:None,local_path='reference.mp4')
        worker.assert_not_called();decode.assert_not_called()

    def test_available_cuda_keeps_the_guarded_gpu_worker(self):
        server=SimpleNamespace(get_system_info=lambda:{'cuda_ready':True,'gpu':{'available':True},'default_budget_mb':4096})
        with tempfile.TemporaryDirectory() as temporary:
            folder=Path(temporary)
            def gpu_worker(*args,**kwargs):
                (folder/'transcript.json').write_text(json.dumps({'language':'en','language_probability':.99,
                    'segments':[dict(start=0,end=2,text='Recognized GPU speech.')]}))
                return True,512,None
            with patch('studio_pipeline.stage_pause') as guard,patch('studio_pipeline._run_worker',side_effect=gpu_worker) as gpu,\
                    patch('studio_av_signals.extract_audio') as cpu_decode:
                result=learning.transcribe(viral_source(),folder,server,lambda stage:None,local_path='reference.mp4')
        guard.assert_called_once();gpu.assert_called_once();cpu_decode.assert_not_called()
        self.assertEqual(result['peak_gpu_mb'],512)

    def test_low_language_confidence_is_still_excluded_before_muse(self):
        transcript={'language':'en','language_probability':.42,'segments':[dict(start=0,end=2,text='Recognized words.')]}
        with tempfile.TemporaryDirectory() as temporary,patch.object(learning,'discover',return_value=([viral_source()],[])),\
                patch.object(learning,'transcribe',return_value=transcript),patch.object(learning,'analyze_mechanisms') as muse:
            with self.assertRaisesRegex(ValueError,'No matching video speech'):
                learning.run_video_research(values({'topic':'Topic'}),Path(temporary),None,lambda snapshot:None,lambda stage:None)
        muse.assert_not_called()

    def test_stage_roles(self):
        self.assertEqual(team.stage_model('Draft 1'),team.MODEL)
        self.assertEqual(team.stage_model('Hook options 1'),team.MODEL)
        self.assertEqual(team.stage_model('Critique 1'),team.MODEL)
        self.assertEqual(team.stage_model('Hook critique 1'),team.MODEL)

    def test_links_and_input_validation(self):
        self.assertEqual(learning.canonical_video('https://youtu.be/abcdefghijk')[0],'youtube')
        for url in ['http://localhost/a','https://example.com/video','https://youtube.com.evil.org/watch?v=abcdefghijk']:
            with self.assertRaises(ValueError):learning.canonical_video(url)
        with self.assertRaises(ValueError):values({'topic':'skin','video_urls':[42]})
        self.assertEqual(values({'topic':'skin'})['research_mode'],'videos')

    def test_sentence_briefs_become_concise_search_terms_without_new_claims(self):
        query=learning.discovery_query({'topic':'Please write a script about coffee and coffee brewing mistakes for my cafe. https://example.com/private',
            'language':'English'})
        self.assertEqual(query,'coffee brewing mistakes cafe #shorts')
        self.assertEqual(learning.discovery_query({'topic':'A funny notebook Reel for forgetful students. 80 blank pages.',
            'language':'English'},broad=True),'notebook #shorts')
        self.assertNotIn('example.com',query)
        hindi=learning.discovery_query({'topic':'शैंपू लगाने के आसान तरीके','language':'Hindi'})
        self.assertIn('शैंपू',hindi)
        with_facts=learning.discovery_query({'topic':'A fun launch video','facts':'Cotton shirt with two pockets','language':'English'})
        self.assertIn('Cotton shirt',with_facts)

    def test_regional_languages_require_matching_recognized_speech(self):
        for name,code in [('Tamil','ta'),('Telugu','te'),('Bengali','bn'),('Marathi','mr'),
                ('Gujarati','gu'),('Kannada','kn'),('Malayalam','ml'),('Punjabi','pa'),('Urdu','ur')]:
            with self.subTest(language=name):
                self.assertTrue(learning.language_fits(name,code))
                self.assertFalse(learning.language_fits(name,'en'))
                self.assertFalse(learning.language_fits(name,'hi'))
        self.assertTrue(learning.language_fits('ta-IN','ta'))
        self.assertTrue(learning.language_fits('Hindi (Roman)','hi'))
        self.assertTrue(learning.language_fits('Hinglish','hi'))
        self.assertTrue(learning.language_fits('English','en'))
        self.assertFalse(learning.language_fits('Unrecognized language','en'))
        self.assertFalse(learning.language_fits('Tamil',None))

    def test_rules_recalled_only_for_matching_language_and_niche(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            brief={'niche':'skincare','language':'Hindi','topic':'Skin'}
            result={'researched_at':'2026-10-20','sources':[viral_source()],
                'rules':[{'rule':'When a worry is specific, test an unexpected explanation.','limits':'A hypothesis','book_ids':['book']} ]}
            learning.remember(root,'research',brief,result)
            learning.remember(root,'research',brief,result)
            self.assertEqual(len(learning.recall(root,brief)),1)
            self.assertEqual(learning.recall(root,dict(brief,language='English')),[])
            self.assertNotIn('transcript',str(learning.recall(root,brief)))

    def test_unknown_under_threshold_and_uploaded_counts_are_never_viral(self):
        self.assertTrue(learning.verified_viral(viral_source()))
        for source in [viral_source(views=99_999),viral_source(views=None),viral_source(views='1M'),
                dict(viral_source(),platform='upload'),dict(viral_source(),metrics_source='title says viral'),
                dict(viral_source(),metrics_observed_at=None),dict(viral_source(),metrics_observed_at='2026-10-29')]:
            self.assertFalse(learning.verified_viral(source),source)

    def test_recovery_uses_public_shorts_cards_but_not_unrelated_links(self):
        brief = {'topic': 'Odd kitchen gadgets spoon rest cooking hacks', 'language': 'English'}
        query, _ = learning.search_plan(brief, recovery=True)[0]
        self.assertEqual(query, 'kitchen gadgets')
        with patch('urllib.request.urlopen') as fetch:
            fetch.return_value.__enter__.return_value.read.return_value = (
                b'"/shorts/aaaaaaaaaaa" {"entityId":"shorts-shelf-item-bbbbbbbbbbb"} '
                b'{"entityId":"shorts-shelf-item-bbbbbbbbbbb"}')
            self.assertEqual(learning.public_shorts_links(query), ['https://www.youtube.com/shorts/bbbbbbbbbbb'])

    def test_discovery_requires_observed_threshold_and_orders_by_real_views(self):
        urls=['https://www.youtube.com/watch?v='+str(i).zfill(11) for i in range(1,5)]
        counts=dict(zip(urls,[99_999,None,100_000,900_000]))
        def extract(url,download=False):
            if url.startswith('https://www.youtube.com/results?'):return {'entries':[{'url':u} for u in urls]}
            return {'title':'Topic question','duration':30,'width':1080,'height':1920,'view_count':counts[url]}
        with patch('yt_dlp.YoutubeDL') as ydl,patch('urllib.request.urlopen',side_effect=OSError('blocked')):
            ydl.return_value.__enter__.return_value.extract_info.side_effect=extract
            sources,warnings=learning.discover(values({'topic':'Topic'}))
        self.assertEqual([source['views'] for source in sources],[900_000,100_000])
        self.assertTrue(all(learning.verified_viral(source) for source in sources))
        self.assertTrue(any('fewer than 100,000' in warning for warning in warnings))
        self.assertTrue(any('unavailable public view counts' in warning for warning in warnings))

    def test_discovery_uses_bounded_popularity_search_and_still_verifies_each_video(self):
        from urllib.parse import parse_qs,urlsplit
        public='https://www.youtube.com/watch?v=abcdefghijk'
        def extract(url,download=False):
            if url.startswith('https://www.youtube.com/results?'):
                query=parse_qs(urlsplit(url).query)
                self.assertEqual(query['sp'],[learning.YOUTUBE_POPULAR_SHORT_FILTER])
                self.assertNotIn('English',query['search_query'][0])
                self.assertIn('#shorts',query['search_query'][0])
                return {'entries':[{'url':public,'view_count':2_000_000,'duration':30}]}
            # Search snippets alone must never establish the public view count.
            self.assertEqual(url,public)
            return {'title':'A notebook idea','duration':30,'width':1080,'height':1920,'view_count':99_999}
        with patch('yt_dlp.YoutubeDL') as ydl,patch('urllib.request.urlopen',side_effect=OSError('blocked')):
            ydl.return_value.__enter__.return_value.extract_info.side_effect=extract
            sources,_=learning.discover(values({'topic':'A funny notebook Reel for forgetful students.'}))
        self.assertEqual(sources,[])
        searches=[call.args[0] for call in ydl.call_args_list if call.args[0].get('extract_flat')]
        self.assertLessEqual(len(searches),2)
        self.assertTrue(all(options['playlistend']==12 for options in searches))

    def test_pipeline_filters_unverified_candidates_before_transcription(self):
        sources=[viral_source('00000000001',99_999),viral_source('00000000002',800_000),viral_source('00000000003',100_000)]
        transcript={'language':'en','language_probability':.98,'segments':[{'start':0,'end':3,'text':'A real question.'}]}
        with tempfile.TemporaryDirectory() as folder,patch.object(learning,'discover',return_value=(sources,[])),\
                patch.object(learning,'transcribe',return_value=transcript) as transcribe,\
                patch.object(learning,'analyze_mechanisms',return_value={'summary':'Observed speech only.','rules':[],'usage':{}}):
            snapshots=[]
            result=learning.run_video_research(values({'topic':'Topic','upload_ids':['a'*32]}),Path(folder),None,snapshots.append,lambda stage:None)
        self.assertEqual([call.args[0]['views'] for call in transcribe.call_args_list],[800_000,100_000])
        self.assertEqual(result['min_views'],100_000)
        self.assertEqual(result['model'],'nvidia/nemotron-3.5-super-vl-120b-a12b')
        self.assertEqual(result['provider'],'nvidia')
        self.assertEqual(len(snapshots[0]['sources']),2)
        self.assertTrue(any('Uploaded samples' in warning for warning in result['warnings']))

    def test_old_or_unverified_learning_memory_is_ignored(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);path=root/'_writer_learning';path.mkdir()
            brief={'niche':'skincare','language':'English','topic':'Skin'}
            old={'niche':'skincare','language':'English','rule':{'rule':'Old uncited advice','limits':'Unknown','book_ids':['book']},'research_id':'old'}
            (path/'rules.json').write_text(json.dumps([old,dict(old,sources=[viral_source(views=99_999)])]),encoding='utf-8')
            self.assertEqual(learning.recall(root,brief),[])
            with self.assertRaisesRegex(ValueError,'verified 100,000'):
                learning.remember(root,'new',brief,{'sources':[viral_source(views=None)],'rules':[]})

    def test_missing_clips_never_fabricates_speech(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(learning,'discover',return_value=([],[])),patch.object(learning,'analyze_mechanisms') as analyze:
            with self.assertRaisesRegex(ValueError,'No matching video speech'):
                learning.run_video_research({'upload_ids':[]},Path(folder),None,lambda x:None,lambda x:None)
            analyze.assert_not_called()

class MechanismEvidenceTests(unittest.TestCase):
    def test_explicit_groq_research_preserves_evidence_and_provider_metadata(self):
        import studio_script_groq as groq
        from studio_script_writer import library
        book=next(c['id'] for c in library()['cards'] if c['kind']=='book')
        transcript={'language':'en','language_probability':.99,'segments':[{'start':2,'end':5,'text':'An actual speech event.'}]}
        video=viral_source()
        rule={'rule':'Delay a concrete answer briefly.','explanation':'A curiosity hypothesis.','limits':'Distribution is unknown.',
            'book_ids':[book],'evidence':[{'video_id':video['id'],'start':2,'end':4,'observation':'The speaker asks a question.'}]}
        answer={'summary':'Observed speech only.','rules':[rule]}
        with tempfile.TemporaryDirectory() as folder,patch.object(learning,'discover',return_value=([video],[])),\
                patch.object(learning,'transcribe',return_value=transcript),\
                patch.object(groq,'nvidia_token',return_value='groq-TESTSECRET'),\
                patch.object(groq,'complete_stage',return_value=(answer,{})) as send,\
                patch.object(team,'chat_json',side_effect=AssertionError('No NVIDIA transport')) as nvidia,\
                patch('studio_script_nvidia.nvidia_token',side_effect=AssertionError('No NVIDIA credential')):
            result=learning.run_video_research(values({'topic':'Topic','analysis_backend':'groq'}),Path(folder),None,lambda x:None,lambda x:None)
            self.assertEqual(send.call_args.args[4],4096)
            self.assertEqual(send.call_args.args[-1],'Research mechanisms')
            self.assertEqual(result['rules'][0]['book_ids'],[book])
            self.assertEqual(result['sources'][0]['views'],100_000)
            self.assertEqual(result['provider'],'groq')
            self.assertEqual(result['model'],groq.MODEL)
            self.assertIn('Groq',result['method'])
            self.assertNotIn('Muse',json.dumps(result))
            self.assertNotIn('groq-TESTSECRET',json.dumps(result))
            self.assertEqual(json.loads((Path(folder)/'mechanisms.json').read_text())['provider'],'groq')
            # Groq output passes through the same timestamp and book validators.
            rule['evidence'][0].update(start=10,end=12)
            with self.assertRaisesRegex(ValueError,'no transcribed speech'):
                learning.analyze_mechanisms({'language':'English','analysis_backend':'groq'},[dict(video,transcript=transcript)])
            rule['evidence'][0].update(start=2,end=4);rule['book_ids']=['invented-book']
            with self.assertRaisesRegex(ValueError,'supplied book'):
                learning.analyze_mechanisms({'language':'English','analysis_backend':'groq'},[dict(video,transcript=transcript)])
        nvidia.assert_not_called()

    def test_nemotron_repairs_invalid_shape_once_without_weakening_citations(self):
        from studio_script_writer import library
        book = next(card['id'] for card in library()['cards'] if card['kind'] == 'book')
        transcript = {'language': 'en', 'segments': [{'start': 0, 'end': 2, 'text': 'Set the spoon down.'}]}
        video = viral_source(transcript=transcript)
        rule = {'rule': 'Show a specific action.', 'explanation': 'An action can orient the viewer.',
                'limits': 'No causal claim.', 'book_ids': [book],
                'evidence': [{'video_id': video['id'], 'start': 0, 'end': 2, 'observation': 'An instruction.'}]}
        good = {'summary': 'A short demonstration.', 'rules': [rule]}
        with patch('studio_script_fast.nvidia_token', return_value='test'), patch(
            'studio_script_fast.complete_stage', side_effect=[({}, {}), (good, {})]) as send:
            result = learning.analyze_mechanisms({'analysis_backend': 'fast', 'language': 'English'}, [video])
            self.assertEqual(send.call_count, 2)
            self.assertEqual(result['rules'][0]['evidence'], rule['evidence'])

    def test_groq_rejects_unverified_views_before_any_model_call(self):
        import studio_script_groq as groq
        with patch.object(groq,'complete_stage') as send,patch.object(groq,'nvidia_token') as key,patch.object(team,'chat_json') as muse:
            for count in [None,99_999]:
                with self.assertRaisesRegex(ValueError,'100,000'):
                    learning.analyze_mechanisms({'language':'English','analysis_backend':'groq'},[viral_source(views=count)])
        send.assert_not_called();key.assert_not_called();muse.assert_not_called()

    def test_evidence_must_overlap_real_transcribed_speech(self):
        from studio_script_writer import library
        book=next(c['id'] for c in library()['cards'] if c['kind']=='book')
        video=viral_source(id='youtube_test',transcript={'language':'en','segments':[{'start':2,'end':5,'text':'An actual speech event.'}]})
        rule={'rule':'When the question is specific, delay its answer briefly.','explanation':'A hypothesis about curiosity.','limits':'Distribution is unknown.','book_ids':[book],'evidence':[{'video_id':'youtube_test','start':2,'end':4,'observation':'The speaker asks a specific question.'}]}
        answer={'summary':'Observed words only.','rules':[rule]}
        with patch.object(team,'chat_json',return_value=(answer,{})):
            result=learning.analyze_mechanisms({'language':'English'},[video])
            self.assertEqual(result['rules'][0]['book_ids'],[book])
            rule['evidence'][0]['start']=10;rule['evidence'][0]['end']=12
            with self.assertRaisesRegex(ValueError,'no transcribed speech'):
                learning.analyze_mechanisms({'language':'English'},[video])

    def test_muse_is_not_called_for_unverified_video_evidence(self):
        with patch.object(team,'chat_json') as model:
            with self.assertRaisesRegex(ValueError,'100,000'):
                learning.analyze_mechanisms({'language':'English'},[viral_source(views=99_999)])
        model.assert_not_called()
