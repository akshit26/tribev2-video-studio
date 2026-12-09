"""Mistral Large 4 writing through the explicitly configured NVIDIA endpoint."""
import sys

from studio_script_nvidia import nvidia_token as credential

MODEL = 'mistralai/mistral-large-4-1t-a52b'
NAME = 'Mistral Large 4'
PROFILE = 'mistral-large4-v4-editor-16k-bounded-capacity-recovery'


def nvidia_token():
    return credential('MISTRAL_API_KEY')


def ready():
    return bool(nvidia_token())


def validate_configuration(brief):
    if not ready():
        raise ValueError('Set MISTRAL_API_KEY to a NVIDIA API key with Mistral model access on the server.')


def stage_model(label):
    return MODEL


def draft_reasoning_effort(tokens, label):
    # Dense research-backed briefs can exhaust 8K tokens on medium reasoning
    # before returning even a 60-second script. Keep reasoning enabled, but
    # reserve the completion allowance for public writing on these stages.
    writing=label.startswith(('Draft','Internal critique','Editor','Hook options','Hook critique'))
    effort = credential('MISTRAL_REASONING_EFFORT') or ('low' if writing else 'medium')
    if effort not in {'low', 'medium', 'high'}:
        raise ValueError('MISTRAL_REASONING_EFFORT must be low, medium or high.')
    return effort


def complete_stage(token, model, system, prompt, tokens, temperature, preview, label):
    from studio_script_team import chat_json
    from studio_script_hf import OutputLimitError
    # Completion tokens include private reasoning. Editing a full script plus
    # openings needs more headroom than the old 8K allowance, even on low.
    budget=max(tokens,14336) if label.startswith('Editor') else tokens
    effort=draft_reasoning_effort(tokens,label)
    try:
        return chat_json(token, MODEL, system, prompt, budget, temperature, preview,
                         reasoning_effort=effort, stream=False)
    except OutputLimitError:
        if budget>=14336:raise
        status=getattr(preview,'status',None)
        if status:status('Output was cut off; resuming this stage once with a 16K output allowance')
        result,usage=chat_json(token, MODEL, system, prompt, 14336, temperature, preview,
                              reasoning_effort=effort, stream=False)
        return result,dict(usage or {},output_limit_retries=1)


def prepare_prompt(prompt, label, request):
    from studio_script_team import prepare_prompt as compact_prompt
    return compact_prompt(prompt, label, request)


def voice_edit(token, result, request):
    return result, None


def run_mistral_writer(output, request, progress):
    from studio_script_hf import run_hf_writer
    return run_hf_writer(output, request, progress, provider=sys.modules[__name__])
