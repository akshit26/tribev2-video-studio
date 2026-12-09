"""Groq provider checks use mocked HTTP only; no account or key is required."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx
import openai

import studio_script_groq as groq


def response(content='{"ok":true}', finish='stop', **message_fields):
    return {'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': content,
            **message_fields}, 'finish_reason': finish}],
            'usage': {'prompt_tokens': 5, 'completion_tokens': 6, 'total_tokens': 11,
                      'private_extension': 'PRIVATE_USAGE'}}


class GroqProviderTests(unittest.TestCase):
    def invoke(self, handler, *, label='Draft 1', tokens=2500, preview=None):
        real = openai.AsyncOpenAI
        def client(**kwargs):
            self.assertEqual(kwargs['base_url'], groq.BASE_URL)
            self.assertEqual(kwargs['max_retries'], 0)
            self.assertEqual(kwargs['timeout'].read, groq.REQUEST_TIMEOUT_SECONDS)
            return real(http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)), **kwargs)
        with patch('openai.AsyncOpenAI', side_effect=client), patch.object(groq, 'credential', return_value=''):
            return groq.complete_stage('groq_TESTONLY', groq.MODEL, 'Return JSON', 'Test',
                                       tokens, .7, preview, label)

    def test_only_groq_credentials_are_resolved_without_nvidia_fallback(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / '.env').write_text('NVIDIA_API_KEY="nv_TESTONLY"\nGEMMA_API_KEY="gemma_TESTONLY"\n', encoding='utf-8')
            with patch('studio_script_nvidia.ROOT', root), patch.dict(os.environ, {}, clear=True):
                self.assertFalse(groq.ready())
                self.assertEqual(groq.nvidia_token(), '')
                with self.assertRaisesRegex(ValueError, 'GROQ_API_KEY'):
                    groq.validate_configuration({})
                with patch.dict(os.environ, {'GROQ_API_KEY': 'groq_TESTONLY'}):
                    self.assertTrue(groq.ready())
                    self.assertEqual(groq.nvidia_token(), 'groq_TESTONLY')
                    groq.validate_configuration({})

    def test_missing_key_never_opens_a_client(self):
        with patch('openai.AsyncOpenAI') as client:
            with self.assertRaisesRegex(ValueError, 'GROQ_API_KEY'):
                groq.chat_completion('', groq.MODEL, 'Return JSON', 'Test', 1200, .7)
        client.assert_not_called()

    def test_sdk_request_uses_groq_json_and_enabled_hidden_reasoning(self):
        seen = []; previews = []
        def handler(request):
            seen.append(json.loads(request.content))
            self.assertEqual(request.url.host, 'api.groq.com')
            self.assertEqual(request.url.path, '/openai/v1/chat/completions')
            self.assertEqual(request.headers['Authorization'], 'Bearer groq_TESTONLY')
            self.assertNotIn('NVCF-POLL-SECONDS', request.headers)
            return httpx.Response(200, json=response(reasoning='PRIVATE_REASONING', reasoning_content='PRIVATE_REASONING'))
        result, usage = self.invoke(handler, preview=previews.append)
        self.assertEqual(result, {'ok': True})
        self.assertEqual(usage, {'prompt_tokens': 5, 'completion_tokens': 6, 'total_tokens': 11})
        body = seen[0]
        self.assertEqual(body['model'], 'openai/gpt-oss-120b')
        self.assertEqual(body['response_format'], {'type': 'json_object'})
        self.assertEqual(body['reasoning_effort'], 'medium')
        self.assertIs(body['include_reasoning'], False)
        self.assertNotIn('reasoning_format', body)
        self.assertIs(body['stream'], False)
        self.assertEqual(body['temperature'], .7)
        self.assertNotIn('PRIVATE', json.dumps([result, usage, previews]))

    def test_json_mode_adds_required_literal_json_instruction(self):
        real=openai.AsyncOpenAI
        def handler(request):
            body=json.loads(request.content)
            if not any('json' in row['content'].lower() for row in body['messages']):
                return httpx.Response(400,json={'error':{'message':'Messages must contain JSON'}})
            return httpx.Response(200,json=response())
        def client(**kwargs):return real(http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),**kwargs)
        with patch('openai.AsyncOpenAI',side_effect=client):
            result,_=groq.chat_completion('test-key',groq.MODEL,'Return only {"final_script":"script"}.','Write a notebook story.',1200,.7)
        self.assertEqual(result,{'ok':True})

    def test_stage_budgets_fit_the_application_free_plan_ceiling(self):
        seen = []
        def handler(request):
            seen.append(json.loads(request.content))
            return httpx.Response(200, json=response())
        cases = [('Hook options 1', 1200, 2224), ('Draft 1', 2500, 3524),
                 ('Internal critique', 1400, 2424), ('Editor and A/B hooks', 3500, 2048),
                 ('Draft 1', 12000, 4096), ('Editor and A/B hooks', 14000, 4096)]
        for label, tokens, expected in cases:
            with self.subTest(label=label, tokens=tokens):
                self.invoke(handler, label=label, tokens=tokens)
                self.assertEqual(seen[-1]['max_completion_tokens'], expected)
                self.assertNotIn('max_tokens', seen[-1])
        self.assertTrue(all(body['max_completion_tokens'] <= 4096 for body in seen))
        self.assertEqual([body['reasoning_effort'] for body in seen],
                         ['medium', 'medium', 'medium', 'low', 'medium', 'low'])

    def test_reasoning_overrides_remain_enabled(self):
        for effort in ('medium', 'high'):
            with self.subTest(effort=effort), patch.object(groq, 'credential', return_value=effort):
                self.assertEqual(groq.draft_reasoning_effort(2500, 'Draft 1'), effort)
                self.assertEqual(groq.draft_reasoning_effort(3500, 'Editor and A/B hooks'), effort)
        with patch.object(groq, 'credential', return_value='none'):
            with self.assertRaisesRegex(ValueError, 'reasoning stays enabled'):
                groq.draft_reasoning_effort(2500, 'Draft 1')

    def test_tagged_thinking_never_enters_results_or_previews(self):
        for content in ('<think>PRIVATE</think>{"ok":true}',
                        '<|channel>analysisPRIVATE<channel|>{"ok":true}',
                        '<|channel>thoughtPRIVATE<channel|>{"ok":true}'):
            with self.subTest(content=content[:20]):
                previews = []
                result, usage = self.invoke(lambda request: httpx.Response(200, json=response(content)), preview=previews.append)
                self.assertEqual(result, {'ok': True})
                self.assertEqual(previews, ['{"ok": true}'])
                self.assertNotIn('PRIVATE', json.dumps([result, usage, previews]))

    def test_partial_or_invalid_content_is_never_previewed_or_accepted(self):
        for content, finish in (('{"ok":true}', 'length'), ('<think>PRIVATE', 'stop'),
                                ('[]', 'stop'), ('not JSON', 'stop')):
            with self.subTest(finish=finish, content=content[:12]):
                previews = []
                with self.assertRaises(ValueError):
                    self.invoke(lambda request: httpx.Response(200, json=response(content, finish)), preview=previews.append)
                self.assertEqual(previews, [])

    def test_http_auth_quota_and_service_errors_are_safe_and_never_retried(self):
        for code, hint in ((401, 'GROQ_API_KEY'), (403, 'permissions'), (429, 'limit'),
                           (500, 'unavailable'), (503, 'unavailable'), (504, 'unavailable')):
            with self.subTest(code=code):
                calls = []
                def handler(request):
                    calls.append(request)
                    return httpx.Response(code, headers={'Retry-After': '0'},
                        json={'error': {'message': 'groq_TESTONLY PRIVATE_PROVIDER_DETAILS'}})
                with self.assertRaises(groq.HostedWriterError) as caught:
                    self.invoke(handler)
                self.assertIn(hint, str(caught.exception))
                self.assertIn('Saved drafts are retained', str(caught.exception))
                self.assertNotIn('groq_TESTONLY', str(caught.exception))
                self.assertNotIn('PRIVATE', str(caught.exception))
                self.assertEqual(len(calls), 1)

    def test_network_and_read_timeout_fail_once_without_leaking_details(self):
        for error, hint in ((httpx.ConnectError, 'connect'), (httpx.ReadTimeout, '90 seconds')):
            with self.subTest(error=error.__name__):
                calls = []
                def handler(request):
                    calls.append(request)
                    raise error('groq_TESTONLY PRIVATE_NETWORK_DETAILS')
                with self.assertRaises(groq.HostedWriterError) as caught:
                    self.invoke(handler)
                self.assertIn(hint, str(caught.exception))
                self.assertNotIn('PRIVATE', str(caught.exception))
                self.assertNotIn('groq_TESTONLY', str(caught.exception))
                self.assertEqual(len(calls), 1)

    def test_entire_operation_has_a_deadline_without_resubmission(self):
        calls = []
        async def handler(request):
            calls.append(request)
            await asyncio.sleep(.3)
            return httpx.Response(200, json=response())
        with patch.object(groq, 'REQUEST_TIMEOUT_SECONDS', .05):
            with self.assertRaisesRegex(groq.HostedWriterError, 'within 0.05 seconds'):
                self.invoke(handler)
        self.assertEqual(len(calls), 1)

    def test_unreadable_api_response_is_sanitized(self):
        for payload in ({'choices': []}, {'choices': 'PRIVATE_PROVIDER_DETAILS'}):
            with self.subTest(payload_type=type(payload['choices']).__name__):
                with self.assertRaises(groq.HostedWriterError) as caught:
                    self.invoke(lambda request: httpx.Response(200, json=payload))
                self.assertNotIn('PRIVATE', str(caught.exception))

    def test_shared_writer_receives_this_provider_without_an_extra_voice_call(self):
        result = {'final_script': 'A completed draft.'}; request = {'brief': {}}
        with patch('studio_script_hf.run_hf_writer', return_value='completed') as run:
            self.assertEqual(groq.run_groq_writer('output', request, 'progress'), 'completed')
        run.assert_called_once_with('output', request, 'progress', provider=groq)
        self.assertEqual(groq.voice_edit('unused', result, request), (result, None))

    def test_actor_critic_editor_pipeline_preserves_selected_hook(self):
        import studio_script_writer as writer
        from actor_critic_fixtures import SCRIPT, BODY, CRITIQUE
        answers = iter([{'final_script': SCRIPT}, CRITIQUE, {'script_body': BODY}])
        calls = []; real = openai.AsyncOpenAI
        def handler(request):
            calls.append(json.loads(request.content))
            return httpx.Response(200, json=response(json.dumps(next(answers)), reasoning='PRIVATE'))
        def client(**kwargs):return real(http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)), **kwargs)
        brief = writer.brief_values({'topic': 'Reusable shower hair catcher', 'content_duration': 'short',
            'facts': 'Silicone insert sits over the shower drain and catches loose hair. Lift it, remove collected hair, rinse and reuse.',
            'writer_backend': 'local', 'language': 'English', 'content_mode': 'ugc'})
        hook = {'spoken': 'If drain hair makes you gag, watch this.', 'angle': 'The drain moment',
                'concept': 'Catch loose hair before cleaning the catcher.', 'payoff': 'Remove the hair and reuse.'}
        def complete(prompt, tokens, label):
            return groq.complete_stage('groq_TESTONLY', groq.MODEL, writer.stage_system_prompt(brief, label),
                prompt, tokens, .7, None, label)[0]
        complete.model = groq.MODEL
        complete.system_prompt = writer.system_prompt(brief)
        complete.stage_systems = True
        saved = []
        with patch.object(groq, 'credential', return_value=''), patch('openai.AsyncOpenAI', side_effect=client):
            result = writer.write_final_script({'brief': brief, 'selected_hook': hook}, complete,
                saved.append, lambda *args: None)
        self.assertTrue(result['approved'], result['best']['assessment']['blockers'])
        self.assertEqual(result['selected_hook'], hook)
        self.assertEqual(writer.locked_hook_issues(result['final_script'], hook), [])
        self.assertEqual(len(calls), 3)
        self.assertEqual([body['reasoning_effort'] for body in calls], ['medium', 'medium', 'low'])
        self.assertNotIn('groq_TESTONLY', json.dumps(saved))
        self.assertNotIn('PRIVATE', json.dumps(saved))


if __name__ == '__main__':
    unittest.main()
