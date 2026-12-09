"""Explicit Groq writer connection with hidden reasoning and no request retries."""
from __future__ import annotations

import json
import sys

from studio_script_hf import HostedWriterError,OutputLimitError
from studio_script_nvidia import nvidia_token as credential

MODEL = 'openai/gpt-oss-120b'
NAME = 'GPT-OSS 120B on Groq'
PROFILE = 'groq-gptoss120b-v1-hidden-reasoning-4096-90s'
BASE_URL = 'https://api.groq.com/openai/v1'
REQUEST_TIMEOUT_SECONDS = 90
# Groq's model supports more, but large reservations can exceed free-plan TPM.
MAX_COMPLETION_TOKENS = 4096


def groq_token():
    return credential('GROQ_API_KEY')


def nvidia_token():
    """Compatibility name required by the shared writer; resolve only Groq's key."""
    return groq_token()


def ready():
    return bool(groq_token())


def validate_configuration(brief):
    if not ready():
        raise ValueError('Set GROQ_API_KEY on the server to use GPT-OSS 120B on Groq.')


def stage_model(label):
    return MODEL


def draft_reasoning_effort(tokens, label):
    effort = credential('SCRIPT_DRAFT_REASONING_EFFORT')
    if effort and effort not in {'medium', 'high'}:
        raise ValueError('SCRIPT_DRAFT_REASONING_EFFORT must be medium or high; reasoning stays enabled.')
    return effort or ('low' if label.startswith('Editor') else 'medium')


def completion_budget(tokens, label=''):
    if tokens > 6000:
        return MAX_COMPLETION_TOKENS
    if label.startswith('Editor'):
        return 2048
    return min(MAX_COMPLETION_TOKENS, max(2048, tokens + 1024))


def _final_answer(content):
    """Ignore unexpected tagged thinking as well as the separate reasoning field."""
    if not isinstance(content, str):
        raise ValueError('Groq must return the requested JSON object without commentary.')
    content = content.lstrip()
    if content.startswith('<think>'):
        _, separator, content = content.partition('</think>')
        if not separator:
            raise ValueError('Groq returned no final answer; saved drafts are retained.')
    if content.lstrip().startswith(('<|channel>analysis', '<|channel>thought')):
        _, separator, content = content.partition('<channel|>')
        if not separator:
            raise ValueError('Groq returned no final answer; saved drafts are retained.')
    return content


def _safe_usage(usage):
    if usage is None:
        return {}
    # Persist token counters only, never provider extensions or response bodies.
    return {key: value for key in ('prompt_tokens', 'completion_tokens', 'total_tokens')
            if type(value := getattr(usage, key, None)) is int and value >= 0}


def chat_completion(token, model, system, prompt, max_tokens, temperature, preview=None,
                    *, reasoning_effort='medium', label=''):
    """One bounded OpenAI-compatible request; only public, complete JSON is used."""
    import asyncio
    import httpx
    from openai import AsyncOpenAI, APIError, APIStatusError, APITimeoutError, APIConnectionError

    if not token:
        raise ValueError('Set GROQ_API_KEY on the server to use GPT-OSS 120B on Groq.')
    if model != MODEL:
        raise ValueError('Choose the configured GPT-OSS 120B model for Groq.')
    if reasoning_effort not in {'low', 'medium', 'high'}:
        raise ValueError('Groq reasoning effort must be low, medium or high; reasoning stays enabled.')

    async def receive():
        json_system='Return only a JSON object matching the requested schema.\n'+system
        timeout = httpx.Timeout(REQUEST_TIMEOUT_SECONDS,
            connect=min(15, REQUEST_TIMEOUT_SECONDS), write=min(30, REQUEST_TIMEOUT_SECONDS),
            pool=min(15, REQUEST_TIMEOUT_SECONDS))
        async with AsyncOpenAI(base_url=BASE_URL, api_key=token, timeout=timeout, max_retries=0) as client:
            response = await client.chat.completions.create(
                model=MODEL,
                messages=[{'role': 'system', 'content': json_system}, {'role': 'user', 'content': prompt}],
                temperature=max(0, min(1, temperature)),
                max_completion_tokens=completion_budget(max_tokens, label),
                response_format={'type': 'json_object'}, stream=False,
                reasoning_effort=reasoning_effort,
                # GPT-OSS uses include_reasoning, not reasoning_format='hidden'.
                # https://console.groq.com/docs/reasoning#GPT-OSS-Models
                extra_body={'include_reasoning': False})
        if not response.choices:
            raise HostedWriterError('Groq returned no completed output. Saved drafts are retained.')
        choice = response.choices[0]
        if choice.finish_reason == 'length':
            raise OutputLimitError('Groq output reached its limit before completion. The writer allows 4,096 tokens including reasoning for account limits; select another engine or retry the unfinished stage. Saved drafts are retained.')
        if choice.finish_reason != 'stop':
            raise HostedWriterError('Groq did not finish the requested stage. Saved drafts are retained.')
        from studio_review_parts import decoded_json
        parsed = decoded_json(_final_answer(choice.message.content))
        if not isinstance(parsed, dict):
            raise ValueError('Groq must return the requested JSON object without commentary.')
        if preview:
            # Serialize only parsed final JSON; never forward a raw provider message.
            preview(json.dumps(parsed, ensure_ascii=False))
        return parsed, _safe_usage(response.usage)

    async def bounded():
        return await asyncio.wait_for(receive(), timeout=REQUEST_TIMEOUT_SECONDS)

    try:
        return asyncio.run(bounded())
    except (TimeoutError, APITimeoutError, httpx.TimeoutException):
        raise HostedWriterError(f'Groq did not return output within {REQUEST_TIMEOUT_SECONDS:g} seconds. Saved drafts are retained; retry manually later.') from None
    except APIStatusError as exc:
        hint = {400: 'Groq rejected this request format',
                401: 'Groq rejected the API key; check GROQ_API_KEY',
                402: 'Groq account access or credits are unavailable',
                403: 'Groq denied model access; check account model permissions',
                404: 'Groq GPT-OSS 120B is unavailable',
                422: 'Groq rejected the request parameters',
                429: 'Groq rate limit or quota reached; wait for the account limit to reset'}.get(exc.status_code,
                    'Groq service is unavailable; retry manually later' if exc.status_code >= 500 else 'Groq request failed')
        if exc.status_code == 429:
            delay = exc.response.headers.get('retry-after', '')
            if delay.isdigit() and len(delay) <= 6:
                hint += f'. Retry this saved job in {delay} seconds'
        raise HostedWriterError(f'{hint} (HTTP {exc.status_code}). Saved drafts are retained.') from None
    except (APIConnectionError, httpx.NetworkError, httpx.ProtocolError):
        raise HostedWriterError('Could not connect to Groq. Check the connection and retry manually later. Saved drafts are retained.') from None
    except (APIError, json.JSONDecodeError, KeyError, IndexError, TypeError, AttributeError, UnicodeError):
        raise HostedWriterError('Groq returned an unreadable response. Saved drafts are retained.') from None


def prepare_prompt(prompt, label, request):
    # Shared prompt preparation is pure text; no NVIDIA connection or key is used.
    from studio_script_team import prepare_prompt as compact_prompt
    return compact_prompt(prompt, label, request)


def complete_stage(token, model, system, prompt, tokens, temperature, preview, label):
    return chat_completion(token, MODEL, system, prompt, tokens, temperature, preview,
                           reasoning_effort=draft_reasoning_effort(tokens, label), label=label)


def voice_edit(token, result, request):
    return result, None


def run_groq_writer(output, request, progress):
    from studio_script_hf import run_hf_writer
    return run_hf_writer(output, request, progress, provider=sys.modules[__name__])
