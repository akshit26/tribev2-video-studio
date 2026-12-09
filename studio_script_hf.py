"""Optional HF-hosted script writing; credentials never enter saved briefs."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent
ENDPOINT = "https://router.huggingface.co/v1/chat/completions"
MODELS = {
    "deepseek-ai/DeepSeek-V4.1-Flash": "DeepSeek V4.1 Flash",
    "deepseek-ai/DeepSeek-V3.2": "DeepSeek V3.2",
    "Qwen/Qwen3-235B-A22B-Instruct-2507": "Qwen3 235B Instruct",
}
DEFAULT_MODEL = next(iter(MODELS))
MAX_CALLS = 24


class HostedWriterError(RuntimeError):
    """Transport/quota failures must not trigger paid automatic retries."""


class OutputLimitError(ValueError):
    """The provider truncated output; this is not a script-length violation."""


def hf_token():
    token = os.environ.get("HF_TOKEN", "").strip()
    if token:
        return token
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == "HF_TOKEN":
                token = value.strip().strip("\"'")
                if token:
                    return token
    from huggingface_hub import get_token
    return get_token()


def configuration():
    from studio_script_local import local_configuration
    from studio_script_nvidia import nvidia_token, MODEL
    nvidia_ready = bool(nvidia_token())
    from studio_script_team import ready
    team_ready=ready()
    from studio_script_fast import ready as fast_ready
    fast_configured=fast_ready()
    from studio_script_groq import ready as groq_ready, MODEL as groq_model
    from studio_script_openai import ready as openai_ready
    groq_configured=groq_ready()
    from studio_script_mistral import ready as mistral_ready, MODEL as mistral_model
    mistral_configured=mistral_ready()
    return {"default_backend": "fast" if fast_configured else "mistral" if mistral_configured else "groq" if groq_configured else "team" if team_ready else "nvidia" if nvidia_ready else "local", "token_configured": bool(hf_token()),
            "team_configured":team_ready,"fast_configured":fast_configured,
            "openai_configured":openai_ready(), "groq_configured":groq_configured,"groq_model":groq_model,
            "mistral_configured":mistral_configured,"mistral_model":mistral_model,
            "nvidia_token_configured": nvidia_ready, "nvidia_model": MODEL,
            "models": [{"id": key, "name": name} for key, name in MODELS.items()],
            "local_models": local_configuration(),
            "pricing_note": "HF hosted inference uses account credits and requires explicit credit-use opt-in. Groq offers a free plan with account quotas. Local generation stays free.",
            "pricing_url": "https://huggingface.co/docs/inference-providers/pricing"}


def validate_configuration(brief):
    if brief.get('writer_backend') == 'openai':
        from studio_script_openai import validate_configuration as validate_openai
        return validate_openai(brief)
    if brief.get('writer_backend')=='mistral':
        from studio_script_mistral import validate_configuration as validate_mistral
        return validate_mistral(brief)
    if brief.get('writer_backend')=='groq':
        from studio_script_groq import validate_configuration as validate_groq
        return validate_groq(brief)
    if brief.get('writer_backend')=='fast':
        from studio_script_fast import validate_configuration as validate_fast
        return validate_fast(brief)
    if brief.get('writer_backend')=='team':
        from studio_script_team import validate_configuration as validate_team
        return validate_team(brief)
    if brief.get("writer_backend") == "nvidia":
        from studio_script_nvidia import validate_configuration as validate_nvidia
        return validate_nvidia(brief)
    if brief.get("writer_backend", "local") != "huggingface":
        return
    if brief.get("hf_credits_allowed") is not True:
        raise ValueError("Hosted generation is disabled. Keep Local for free use, or explicitly allow Hugging Face credit usage.")
    if brief.get("hf_model") not in MODELS:
        raise ValueError("Choose a supported Hugging Face writer model.")
    if not hf_token():
        raise ValueError("Set HF_TOKEN in the server environment or .env, or sign in with hf auth login. The token needs Inference Providers permission.")


def chat_completion(token, model, system, prompt, max_tokens, temperature):
    body = {"model": model + ":cheapest", "messages": [
        {"role": "system", "content": system}, {"role": "user", "content": prompt}],
        "max_tokens": min(max_tokens, 12000), "temperature": temperature,
        "response_format": {"type": "json_object"}, "stream": False}
    request = urllib.request.Request(ENDPOINT, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            data = json.load(response)
    except urllib.error.HTTPError as exc:
        messages = {
            400: "HF rejected the model request or JSON output settings. Choose another hosted model.",
            401: "HF token was rejected. Update HF_TOKEN on the server.",
            402: "HF credits are unavailable or exhausted. Switch to Local for free generation; no credits were purchased.",
            403: "HF token needs Make calls to Inference Providers permission and access to this model.",
            404: "This model is not currently served through the HF router. Choose another model.",
            429: "HF rate limit reached. Retry later or use Local.",
        }
        raise HostedWriterError(messages.get(exc.code, f"HF inference unavailable (HTTP {exc.code}). Saved work is retained.")) from None
    except (OSError, TimeoutError, ValueError):
        raise HostedWriterError("HF connection timed out or returned an unreadable response. Saved work is retained; retry manually to avoid duplicate billed requests.") from None
    try:
        choice = data["choices"][0]
        content = choice["message"]["content"]
        if choice.get("finish_reason") == "length":
            raise ValueError("Hosted output reached its token limit; return shorter JSON fields.")
        from studio_review_parts import decoded_json
        parsed = decoded_json(content)
        if parsed is None:
            raise ValueError("Hosted model must return a JSON object, without commentary.")
        return parsed, data.get("usage", {})
    except (KeyError, IndexError, TypeError, AttributeError):
        raise ValueError("HF returned no usable script response.") from None


def run_hf_writer(output, request, progress, provider=None):
    from studio_pipeline import _write_json
    from studio_review_cache import CompletionCache
    from studio_script_writer import SYSTEM, WRITER_VERSION, library, run_writer, system_prompt, stage_system_prompt
    from studio_script_examples import catalog
    from studio_evaluation import CRITIC_SYSTEM
    from studio_editor import EDITOR_SYSTEM
    brief = request["brief"]
    SYSTEM = system_prompt(brief)
    validate_configuration(brief)
    backend = brief.get('writer_backend','nvidia') if provider else "huggingface"
    if provider:
        model = provider.MODEL
        token = provider.api_key() if hasattr(provider, "api_key") else provider.nvidia_token()
    else:
        model, token = brief["hf_model"], hf_token()
    effort_profile=provider.draft_reasoning_effort(2500,'Draft 1') if provider and hasattr(provider,'draft_reasoning_effort') else None
    signature = hashlib.sha256(json.dumps(["hosted-writer-v4", backend, model, getattr(provider, "PROFILE", None), effort_profile, SYSTEM, CRITIC_SYSTEM, EDITOR_SYSTEM, WRITER_VERSION, library(), catalog()], sort_keys=True).encode()).hexdigest()
    prefix = backend if provider else "hf"
    path = output / (prefix + "_writer_checkpoint.json")
    try:
        checkpoint = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        checkpoint = {}
    cache = CompletionCache(checkpoint, signature)
    stats = {"backend": backend, "model": model, "calls_this_run": 0, "cache_hits": 0, "usage": [], "stage_timings": []}
    fraction = 0
    last_call = {}

    def report(value, stage):
        nonlocal fraction
        fraction = value
        progress(1 + 98*value, stage)

    def complete_call(prompt, tokens, label):
        if provider and hasattr(provider,'prepare_prompt'):
            prompt=provider.prepare_prompt(prompt,label,request)
        prompt_hash = hashlib.sha256((prompt + str(tokens)).encode()).hexdigest()
        last_call.update(label=label,prompt_hash=prompt_hash)
        cached = cache.get(label, prompt_hash)
        if cached:
            stats["cache_hits"] += 1
            return cached["result"]
        if stats["calls_this_run"] >= MAX_CALLS:
            raise HostedWriterError("Hosted request limit reached for this run. Saved drafts are retained; retry or switch to Local.")
        display=provider.stage_model(label) if provider and hasattr(provider,'stage_model') else provider.NAME if provider else MODELS[model]
        progress(1 + 98*fraction, f"{display}: {label}")
        stats["calls_this_run"] += 1
        creative = label.startswith(("Hook options", "Draft", "Editor")) and "repair" not in label
        temperature = .85 if creative and label.startswith("Hook options") else .7 if creative else 0
        stage_system=stage_system_prompt(brief,label,request.get('selected_hook'))
        if provider:
            import time
            last_preview = 0
            def preview(content):
                nonlocal last_preview
                if not label.startswith("Draft") or time.monotonic() - last_preview < .5:
                    return
                from studio_script_writer import spoken_preview
                paragraphs = spoken_preview(content)
                if paragraphs:
                    _write_json(output / "script_live.json", {"paragraphs": paragraphs, "validated": False, "reviewed": False})
                    last_preview = time.monotonic()
            preview.status=lambda message:progress(1 + 98*fraction, f'{display}: {label} — {message}')
            if hasattr(provider,'complete_stage'):
                result,usage=provider.complete_stage(token,model,stage_system,prompt,tokens,.7 if creative else 0,preview,label)
            else:
                result, usage = provider.chat_completion(token, model, stage_system, prompt, tokens, .7 if creative else 0, preview)
            if not brief.get('content_duration') and label.startswith('Draft') and 'repair' not in label and 'final_script' not in result:
                progress(1 + 98*fraction, "Making the speech sound natural")
                try:
                    if stats['calls_this_run'] >= MAX_CALLS:
                        raise HostedWriterError('Hosted request limit reached before the voice edit.')
                    # A voice edit is one bounded extra call; never an automatic retry.
                    stats['calls_this_run'] += 1
                    result, edit_usage = provider.voice_edit(token, result, request)
                    if edit_usage is None:
                        stats['calls_this_run'] -= 1
                    if edit_usage:
                        stats['usage'].append(edit_usage)
                except (ValueError, HostedWriterError):
                    if isinstance(result,dict) and isinstance(result.get('scenes'),list):
                        warnings=result.get('missing_proof')
                        result['missing_proof']=(warnings if isinstance(warnings,list) else [])[:9]+['Natural-voice edit could not complete; review the original draft wording.']
                    stats.setdefault('warnings',[]).append('Natural-voice edit unavailable; original generated text retained.')
        else:
            result, usage = chat_completion(token, model, stage_system, prompt, tokens, temperature)
        stats["usage"].append(usage)
        cache.remember(label, prompt_hash, result)
        _write_json(path, cache.snapshot())
        _write_json(output / (prefix + "_writer_usage.json"), stats)
        return result

    def complete(prompt,tokens,label):
        import time
        started=time.monotonic()
        before_hits=stats['cache_hits']
        status='failed'
        try:
            result=complete_call(prompt,tokens,label)
            status='completed'
            return result
        finally:
            stats['stage_timings'].append({'stage':label,'elapsed_seconds':round(time.monotonic()-started,3),
                'status':status,'cache_hit':stats['cache_hits']>before_hits})

    def reject(prompt,tokens,label):
        if provider and hasattr(provider,'prepare_prompt'):
            prompt=provider.prepare_prompt(prompt,label,request)
        prompt_hash=hashlib.sha256((prompt+str(tokens)).encode()).hexdigest()
        cache.reject(label,prompt_hash)
        _write_json(path,cache.snapshot())
    complete.reject=reject
    def reject_last(label):
        if last_call.get('label')==label:
            cache.reject(label,last_call['prompt_hash'])
            _write_json(path,cache.snapshot())
    complete.reject_last=reject_last
    complete.system_prompt=SYSTEM
    complete.model=model
    complete.stage_systems=True

    try:
        run_writer(output, complete, report)
    finally:
        _write_json(output / (prefix + "_writer_usage.json"), stats)
