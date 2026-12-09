"""Quick intake, concept selection and verbatim hook regression coverage."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import studio_script_writer as writer
from actor_critic_fixtures import BODY, CRITIQUE, EDIT, SCRIPT


class QuickIntakeTests(unittest.TestCase):
    def test_sparse_dry_hair_brief_uses_distinct_conflicts_without_inventing_product_facts(self):
        brief=writer.brief_values({'topic':'Coconut shampoo','facts':'Plum coconut shampoo',
                                 'creative_notes':'One speaker, dry hair frustration as a rant.'})
        premises=writer.hook_premises(brief)
        self.assertEqual(len(premises),4)
        self.assertEqual(len({p['premise'] for p in premises}),4)
        self.assertEqual(writer.hook_premises(dict(brief,creative_notes='',guidelines='')),[])
        from studio_script_team import prepare_prompt
        prompt=prepare_prompt('Old prompt','Hook options 1',{'brief':brief})
        for premise in premises:self.assertIn(premise['premise'],prompt)
        self.assertIn('Do not invent label lessons',prompt)

    def test_hook_review_flags_empty_templates_but_accepts_a_natural_two_beat_line(self):
        brief=writer.brief_values({'topic':'Coconut shampoo','facts':'Plum coconut shampoo','require_viral_research':True})
        def option(spoken):return {'spoken':spoken,'visual':'','overlay':'','payoff':'A hypothetical getting-ready sketch.'}
        for spoken in ('My dry hair is furious every single morning.','You will love this game-changer.','A shampoo can just be a shampoo.'):
            self.assertTrue(writer.hook_usage_issues([option(spoken)],brief),spoken)
        spoken='My keys are ready. My hair has other plans.'
        self.assertEqual(writer.hook_usage_issues([option(spoken)],brief),[])
        duplicated=writer.hook_usage_issues([option(spoken),option(spoken)],brief)
        self.assertEqual(duplicated[0]['index'],2)

    def test_prompt_only_intake_keeps_guidelines_and_optional_samples(self):
        brief=writer.brief_values({'prompt':'A relatable notebook video for students.',
            'guidelines':'Keep it casual. No invented testimonials.',
            'reference_video_urls':'https://www.youtube.com/shorts/example\nhttps://www.instagram.com/reel/example/'})
        self.assertEqual(brief['topic'],'A relatable notebook video for students.')
        self.assertEqual(brief['facts'],brief['prompt'])
        self.assertEqual(brief['guidelines'],'Keep it casual. No invented testimonials.')
        self.assertEqual(len(brief['reference_video_urls']),2)
        self.assertEqual(writer.compact_brief(brief)['reference_video_urls'],brief['reference_video_urls'])
        self.assertEqual(len(writer.script_type_recommendations(brief)),3)

    def test_optional_facts_do_not_discard_claims_supplied_in_quick_brief(self):
        brief=writer.brief_values({'topic':'A simple video for our non-drying face wash'})
        self.assertEqual(writer.claim_issues('A non-drying face wash.',brief),[])

    def test_invalid_sample_inputs_and_research_preference_are_rejected(self):
        for values in ({'reference_video_urls':['javascript:alert(1)']},
                       {'reference_video_urls':['https://example.com']*4},
                       {'reference_video_urls':['https://user:secret@example.com/video']},
                       {'require_viral_research':'yes'}):
            with self.subTest(values=values),self.assertRaises(ValueError):
                writer.brief_values(dict(topic='Notebook',**values))

    def test_hook_mode_saves_four_concepts_then_waits_for_a_selection(self):
        brief=writer.brief_values({'topic':'Notebook','facts':'80 blank pages.',
            'require_viral_research':True,'guidelines':'Keep the notebook closed.'})
        brief['research_context']={'sources':[{'id':'S1','url':'https://example.com/video','views':120000}]}
        options=[{'angle':f'Idea {i}','concept':f'A distinct idea {i}.','spoken':f'Keep idea number {i} on the page.',
                  'payoff':'A small thought becomes a useful note.'} for i in range(1,5)]
        complete=Mock(side_effect=[{'hooks':options},{'issues':[]}])
        with tempfile.TemporaryDirectory() as folder:
            output=Path(folder)
            (output/'review_input.json').write_text(json.dumps({'script_request':{'brief':brief,'mode':'hooks'}}))
            writer.run_writer(output,complete,lambda *args:None)
            saved=json.loads((output/'hooks.json').read_text())
            self.assertEqual(len(saved['hooks']),4)
            self.assertEqual(saved['review_status'],'reviewed')
            self.assertTrue(saved['format_recommendations'])
            self.assertFalse((output/'script_result.json').exists())
        self.assertEqual(complete.call_count,2)
        self.assertIn('120000',complete.call_args_list[0].args[0])
        self.assertIn('Keep the notebook closed.',complete.call_args_list[0].args[0])

    def test_hosted_providers_receive_hook_stage_schemas(self):
        from types import SimpleNamespace
        from studio_script_hf import run_hf_writer
        hooks=[{'angle':str(i),'concept':f'Distinct idea {i}.','spoken':f'Write idea number {i} before it disappears.',
                'payoff':'Put one thought on the page.'} for i in range(4)]
        systems=[]
        def send(token,model,system,prompt,tokens,temperature,preview,label):
            systems.append((label,system))
            return ({'issues':[]} if label.startswith('Hook critique') else {'hooks':hooks}),{}
        provider=SimpleNamespace(MODEL='test-model',NAME='Test',PROFILE='hook-schema',
            nvidia_token=lambda:'test-only',complete_stage=send)
        brief=writer.brief_values({'topic':'Notebook','writer_backend':'fast'})
        with tempfile.TemporaryDirectory() as folder,patch('studio_script_hf.validate_configuration'):
            output=Path(folder);request={'brief':brief,'mode':'hooks'}
            (output/'review_input.json').write_text(json.dumps({'script_request':request}))
            run_hf_writer(output,request,lambda *args:None,provider)
            self.assertEqual(len(json.loads((output/'hooks.json').read_text())['hooks']),4)
        self.assertEqual([label for label,system in systems],['Hook options 1','Hook critique 1'])
        self.assertIn('JSON hooks or replacements',systems[0][1])
        self.assertIn('"issues"',systems[1][1])


class LockedHookTests(unittest.TestCase):
    def brief(self):
        return writer.brief_values({'topic':'Reusable shower hair catcher','content_duration':'short',
            'facts':'Silicone insert sits over the shower drain and catches loose hair. Lift it, remove collected hair, rinse and reuse.',
            'writer_backend':'fast'})

    def test_actor_and_editor_cannot_replace_selected_hook_during_refinement(self):
        selected={'spoken':'If drain hair makes you gag, watch this.',
                  'angle':'The gross drain moment','concept':'Catch loose hair before cleaning the catcher.',
                  'payoff':'Remove the collected hair and reuse it.'}
        alternative=copy.deepcopy(EDIT)
        alternative['hooks'][0]['text']='A replacement opening from the editor.'
        complete=Mock(side_effect=[{'final_script':SCRIPT.replace(selected['spoken'],'The actor changed the opening.')},CRITIQUE,alternative])
        drafts=[]
        result=writer.write_final_script({'brief':self.brief(),'selected_hook':selected,
            'previous_script':{'final_script':SCRIPT},'revision_notes':'Make the body sharper.'},complete,lambda row:None,lambda *args:None,drafts.append)
        self.assertTrue(result['approved'],result['best']['assessment']['blockers'])
        self.assertEqual(result['selected_hook'],selected)
        self.assertEqual(result['ab_hooks'][0]['text'],selected['spoken'])
        self.assertEqual(len(result['ab_hooks']),1)
        for draft in drafts:
            self.assertEqual(writer.locked_hook_issues(draft['final_script'],selected),[])
        self.assertNotIn('replacement opening',result['final_script'])
        self.assertIn('LOCKED_HOOK',complete.call_args.args[0])

    def test_interrupted_editor_retains_chosen_opening_in_saved_draft(self):
        selected={'spoken':'That shower drain has collected enough hair.'}
        complete=Mock(side_effect=[{'final_script':SCRIPT},RuntimeError('Critic offline')])
        result=writer.write_final_script({'brief':self.brief(),'selected_hook':selected},complete,lambda row:None,lambda *args:None)
        self.assertFalse(result['approved'])
        self.assertEqual(writer.locked_hook_issues(result['final_script'],selected),[])
        self.assertEqual(result['selected_hook'],selected)

    def test_unsafe_locked_hook_is_flagged_without_silently_changing_it(self):
        selected={'spoken':'This catcher catches every strand.'}
        complete=Mock(side_effect=[{'final_script':SCRIPT},CRITIQUE,{'script_body':BODY}])
        result=writer.write_final_script({'brief':self.brief(),'selected_hook':selected},complete,lambda row:None,lambda *args:None)
        self.assertFalse(result['approved'])
        self.assertIn(selected['spoken'],result['final_script'])
        self.assertIn('Unsupported universal collection',' '.join(result['best']['assessment']['blockers']))


class QuickIntakeAPITests(unittest.TestCase):
    def test_required_viral_research_blocks_generation_before_scheduling(self):
        from fastapi.testclient import TestClient
        import studio_server as server
        with patch.object(server._executor,'submit') as submit,TestClient(server.app,base_url='http://127.0.0.1:8765') as client:
            response=client.post('/api/scripts',json={'brief':{'prompt':'A notebook video.',
                'writer_backend':'fast','require_viral_research':True},'mode':'hooks'})
            self.assertEqual(response.status_code,422,response.text)
            self.assertIn('100K',response.text)
            submit.assert_not_called()

    def test_revision_inherits_the_chosen_hook_from_saved_parent(self):
        from fastapi.testclient import TestClient
        import studio_server as server
        selected={'angle':'The original','spoken':'Keep this exact opening.','concept':'A notebook idea.',
                  'payoff':'Write the idea down.','visual':'','overlay':''}
        brief=writer.brief_values({'topic':'Notebook','writer_backend':'fast'})
        with tempfile.TemporaryDirectory() as folder,patch.object(server,'RESULTS_DIR',Path(folder)),patch.object(server,'_active_job',None),patch.object(server._executor,'submit'),patch('studio_script_hf.validate_configuration'):
            parent='a'*32;directory=Path(folder)/'_scripts'/parent;directory.mkdir(parents=True)
            (directory/'state.json').write_text(json.dumps({'id':parent,'status':'completed','stage':'Ready','brief':brief}))
            (directory/'script_result.json').write_text(json.dumps({'selected_hook':selected,'best':{'script':{'final_script':SCRIPT},'assessment':{'score':None,'blockers':[]}},'history':[]}))
            with TestClient(server.app,base_url='http://127.0.0.1:8765') as client:
                payload={'brief':brief,'mode':'script','parent_script_id':parent,'previous_script':{'final_script':SCRIPT},'revision_notes':'Make the ending sharper.'}
                response=client.post('/api/scripts',json=payload)
                self.assertEqual(response.status_code,202,response.text)
                saved=json.loads((Path(folder)/'_scripts'/response.json()['id']/'review_input.json').read_text())
                self.assertEqual(saved['script_request']['selected_hook'],selected)
                server._active_job=None
                payload['selected_hook']=dict(selected,spoken='An unwanted replacement.')
                self.assertEqual(client.post('/api/scripts',json=payload).status_code,422)


if __name__=='__main__':unittest.main()
