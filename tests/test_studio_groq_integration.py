"""Groq engine selection, API dispatch and saved-job recovery without network calls."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import studio_script_groq as groq
import studio_script_hf as hf
import studio_script_writer as writer
import studio_server as server

from actor_critic_fixtures import SCRIPT


TEST_KEY = 'groq_TESTONLY_NOT_A_REAL_KEY'
LOCKED_HOOK = {
    'spoken': 'If drain hair makes you gag, watch this.',
    'angle': 'The drain moment',
    'concept': 'Catch loose hair before cleaning the catcher.',
    'payoff': 'Remove the collected hair and reuse the catcher.',
}


class GroqIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for change in (
            patch.object(server, 'RESULTS_DIR', self.root),
            patch.object(server, '_active_job', None),
            patch.object(server, 'require_memory', side_effect=AssertionError('Groq must not reserve local GPU memory')),
        ):
            change.start()
            self.addCleanup(change.stop)
        self.client = TestClient(server.app, base_url='http://127.0.0.1:8765')
        self.addCleanup(self.client.close)

    @staticmethod
    def credential(name):
        if name == 'GROQ_API_KEY':
            return TEST_KEY
        if name == 'SCRIPT_DRAFT_REASONING_EFFORT':
            return ''
        raise AssertionError('Groq must resolve only its own API credential')

    def saved_failed_job(self):
        sid = 'b' * 32
        path = self.root / '_scripts' / sid
        path.mkdir(parents=True)
        brief = writer.brief_values({
            'topic': 'Reusable shower hair catcher', 'writer_backend': 'team',
            'facts': 'Silicone insert sits over the shower drain and catches loose hair. Lift it, remove collected hair, rinse and reuse.',
            'language': 'English', 'content_duration': 'short', 'content_mode': 'ugc',
            'guidelines': 'Keep the chosen opening and make the body conversational.',
            'reference_video_urls': ['https://example.com/sample-video'],
        })
        brief.update(generation_seed=123, brand_context={'name': 'Saved brand'}, hf_credits_allowed=True)
        request = {
            'mode': 'script', 'brief': brief, 'selected_hook': copy.deepcopy(LOCKED_HOOK),
            'previous_script': {'final_script': SCRIPT}, 'revision_notes': 'Make only the ending less formal.',
            'parent_script_id': 'a' * 32, 'scene_index': None,
        }
        (path / 'state.json').write_text(json.dumps({
            'id': sid, 'status': 'failed', 'stage': 'Provider unavailable', 'brief': brief,
        }), encoding='utf-8')
        (path / 'review_input.json').write_text(json.dumps({'script_request': request}), encoding='utf-8')
        retained = {
            'script_draft.json': json.dumps({'final_script': SCRIPT}),
            'edited_script.json': json.dumps({'final_script': SCRIPT + ' Keep this manual edit.'}),
            'team_writer_checkpoint.json': '{"saved_nvidia_completion":true}',
        }
        for name, content in retained.items():
            (path / name).write_text(content, encoding='utf-8')
        return sid, path, request, retained

    def test_engine_configuration_prefers_groq_and_exposes_only_key_presence(self):
        with patch.object(groq, 'credential', side_effect=self.credential), \
                patch.object(hf, 'hf_token', return_value='hf_TESTONLY'), \
                patch('studio_script_nvidia.nvidia_token', return_value='nvidia_TESTONLY'), \
                patch('studio_script_team.ready', return_value=True), \
                patch('studio_script_fast.ready', return_value=True), \
                patch('studio_script_mistral.ready', return_value=False):
            response = self.client.get('/api/scripts/engines')
        self.assertEqual(response.status_code, 200, response.text)
        config = response.json()
        self.assertEqual(config['default_backend'], 'fast')
        self.assertTrue(config['groq_configured'])
        self.assertEqual(config['groq_model'], groq.MODEL)
        for secret in (TEST_KEY, 'hf_TESTONLY', 'nvidia_TESTONLY'):
            self.assertNotIn(secret, response.text)

    def test_nvidia_configuration_does_not_mark_groq_as_configured(self):
        with patch.object(groq, 'groq_token', return_value=''), \
                patch.object(hf, 'hf_token', return_value=None), \
                patch('studio_script_nvidia.nvidia_token', return_value='nvidia_TESTONLY'), \
                patch('studio_script_team.ready', return_value=True), \
                patch('studio_script_fast.ready', return_value=True), \
                patch('studio_script_mistral.ready', return_value=False):
            config = self.client.get('/api/scripts/engines').json()
        self.assertFalse(config['groq_configured'])
        self.assertEqual(config['default_backend'], 'fast')

    def test_post_hooks_dispatches_groq_and_returns_four_reviewed_concepts(self):
        options = [
            {'angle': 'Fleeting idea', 'concept': 'Catch a thought before a distraction arrives.',
             'spoken': 'Your next idea deserves more than a disappearing thought.'},
            {'angle': 'Empty page', 'concept': 'Treat the blank page as space for an unfinished idea.',
             'spoken': 'Blank pages make terrible places to hide a thought.'},
            {'angle': 'Grocery priority', 'concept': 'A practical list competes with a grand idea.',
             'spoken': 'Eighty blank pages, and the grocery list gets priority.'},
            {'angle': 'Busy moment', 'concept': 'An ordinary interruption creates a reason to write.',
             'spoken': 'The best ideas arrive when your hands are busy.'},
        ]
        for option in options:
            option['payoff'] = 'Write the thought on one of the 80 blank pages.'
        calls = []

        def complete(token, model, system, prompt, tokens, temperature, preview=None, **kwargs):
            calls.append((token, model, kwargs['label'], system))
            return ({'issues': []} if kwargs['label'].startswith('Hook critique') else {'hooks': options}), {}

        with patch.object(groq, 'credential', side_effect=self.credential), \
                patch.object(groq, 'chat_completion', side_effect=complete), \
                patch.object(server._executor, 'submit') as submit, \
                patch('studio_script_team.run_team_writer', side_effect=AssertionError('Wrong provider')), \
                patch('studio_script_fast.run_fast_writer', side_effect=AssertionError('Wrong provider')), \
                patch('studio_pipeline._run_worker', side_effect=AssertionError('Groq must not run a local model')):
            response = self.client.post('/api/scripts', json={
                'mode': 'hooks', 'brief': {'topic': 'Notebook', 'facts': 'A notebook with 80 blank pages.',
                                         'writer_backend': 'groq', 'require_viral_research': False},
            })
            self.assertEqual(response.status_code, 202, response.text)
            process, sid, request = submit.call_args.args
            self.assertEqual(request['brief']['writer_backend'], 'groq')
            process(sid, request)
            saved = self.client.get('/api/scripts/' + sid).json()
        self.assertEqual(saved['status'], 'completed', saved)
        self.assertEqual(saved['hook_options']['review_status'], 'reviewed')
        self.assertEqual(len(saved['hook_options']['hooks']), 4)
        self.assertEqual([row['concept'] for row in saved['hook_options']['hooks']],
                         [row['concept'] for row in options])
        self.assertEqual([call[2] for call in calls], ['Hook options 1', 'Hook critique 1'])
        self.assertTrue(all(call[:2] == (TEST_KEY, groq.MODEL) for call in calls))
        self.assertIn('hooks', calls[0][3])
        self.assertIn('issues', calls[1][3])
        self.assertIsNone(server._active_job)
        for artifact in (self.root / '_scripts' / sid).glob('*.json'):
            self.assertNotIn(TEST_KEY, artifact.read_text(encoding='utf-8'))

    def test_explicit_groq_retry_keeps_locked_hook_context_and_saved_work(self):
        sid, path, original, retained = self.saved_failed_job()
        with patch.object(groq, 'credential', side_effect=self.credential), \
                patch.object(server._executor, 'submit') as submit:
            response = self.client.post('/api/scripts/' + sid + '/retry', json={'writer_backend': 'groq'})
        self.assertEqual(response.status_code, 202, response.text)
        process, queued_id, queued = submit.call_args.args
        self.assertEqual(queued_id, sid)
        expected = copy.deepcopy(original)
        expected['brief'].update(writer_backend='groq', hf_credits_allowed=False)
        self.assertEqual(queued, expected)
        self.assertEqual(json.loads((path / 'review_input.json').read_text(encoding='utf-8'))['script_request'], expected)
        self.assertEqual(response.json()['brief'], expected['brief'])
        self.assertEqual(response.json()['result']['best']['script']['final_script'], SCRIPT)
        for name, content in retained.items():
            self.assertEqual((path / name).read_text(encoding='utf-8'), content)
        self.assertEqual(queued['selected_hook']['spoken'], LOCKED_HOOK['spoken'])

    def test_missing_groq_key_rejects_creation_before_scheduling(self):
        with patch.object(groq, 'groq_token', return_value=''), \
                patch('studio_script_nvidia.nvidia_token', return_value='nvidia_TESTONLY'), \
                patch.object(server._executor, 'submit') as submit:
            response = self.client.post('/api/scripts', json={
                'mode': 'hooks', 'brief': {'topic': 'Notebook', 'writer_backend': 'groq'},
            })
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn('GROQ_API_KEY', response.json()['detail'])
        submit.assert_not_called()
        self.assertIsNone(server._active_job)
        self.assertFalse((self.root / '_scripts').exists())

    def test_missing_groq_key_rejects_retry_without_changing_saved_work(self):
        sid, path, original, retained = self.saved_failed_job()
        before = {file.name: file.read_bytes() for file in path.glob('*.json')}
        with patch.object(groq, 'groq_token', return_value=''), \
                patch('studio_script_nvidia.nvidia_token', return_value='nvidia_TESTONLY'), \
                patch.object(server._executor, 'submit') as submit:
            response = self.client.post('/api/scripts/' + sid + '/retry', json={'writer_backend': 'groq'})
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn('GROQ_API_KEY', response.json()['detail'])
        submit.assert_not_called()
        self.assertIsNone(server._active_job)
        self.assertEqual({file.name: file.read_bytes() for file in path.glob('*.json')}, before)


if __name__ == '__main__':
    unittest.main()
