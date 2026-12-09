"""OpenAI writer and source-analysis provider for Studio."""
import json
import sys

from openai import APIError, APIStatusError, OpenAI

from studio_script_hf import HostedWriterError, OutputLimitError
from studio_script_nvidia import nvidia_token as credential

MODEL = "gpt-4.1-mini"
NAME = "OpenAI GPT-4.1 mini"


def api_key():
    return credential("OPENAI_API_KEY")


def ready():
    return bool(api_key())


def validate_configuration(brief):
    if not ready():
        raise ValueError("Set OPENAI_API_KEY on the server to use the OpenAI writer.")


def complete_stage(token, model, system, prompt, tokens, temperature, preview, label):
    try:
        with OpenAI(api_key=token, base_url="https://api.openai.com/v1", timeout=90, max_retries=0) as client:
            response = client.chat.completions.create(
                model=model,
                messages=[{"role": "system", "content": system + " Return a JSON object."},
                          {"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
                max_completion_tokens=min(tokens, 16384),
                temperature=temperature,
            )
    except APIStatusError as exc:
        raise HostedWriterError(f"OpenAI returned HTTP {exc.status_code}. Check API access and quota before retrying.") from None
    except APIError:
        raise HostedWriterError("OpenAI could not complete the request. Check the connection and retry.") from None
    choice = response.choices[0] if response.choices else None
    if choice and choice.finish_reason == "length":
        raise OutputLimitError("OpenAI reached the output limit before completing this stage.")
    if not choice or choice.finish_reason != "stop" or not choice.message.content:
        raise HostedWriterError("OpenAI returned no completed answer.")
    result = json.loads(choice.message.content)
    if not isinstance(result, dict):
        raise ValueError("OpenAI returned an invalid JSON object.")
    return result, response.usage.model_dump() if response.usage else {}


def voice_edit(token, result, request):
    return result, None


def run_openai_writer(output, request, progress):
    from studio_script_hf import run_hf_writer
    return run_hf_writer(output, request, progress, provider=sys.modules[__name__])
