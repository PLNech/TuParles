"""LLM-judge scoring for the code-switch eval — the third signal, report-only.

Why a judge at all: plain WER overcounts when the surface form varies
legitimately. "14/03", "le 14 mars" and "quatorze mars" are the same
utterance, yet a word-level edit distance calls two of the three wrong. An
LLM judge counts *real* errors against the reference instead — wrong number,
dropped or invented content, wrong meaning — the method the 2026 literature
puts at 92–94% human agreement where WER candidate-selection sits at 63%
(arXiv 2604.21928; see docs/research/2026-11-08-woof-tts-and-eval-sweep.md
§1). Like WER, it is a trend signal and never a gate: the harness records the
verdict but asserts nothing on it.

Configuration comes from the environment only — no settings file, no
hardcoded endpoint — so a run without a judge behaves exactly as before:

    TUPARLES_JUDGE_BASE_URL   OpenAI-compatible endpoint, e.g.
                              http://127.0.0.1:8080/v1
    TUPARLES_JUDGE_MODEL      model name to request
    TUPARLES_JUDGE_API_KEY    optional; sent as a Bearer header when set

Dependency-free on purpose, like eval.py: stdlib urllib.request only, so the
portable core stays importable under Chaquopy and on the /stt/ server.
"""

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field

# A local judge answers in seconds; 30 s also covers a cold model load.
_TIMEOUT = 30.0

_VERDICTS = ("match", "paraphrase", "error")

_PROMPT = """\
You are scoring an automatic speech-recognition transcript. The speaker was \
dictating in code-switched French and English (French is the base language, \
English terms drop in mid-sentence — "on va fan out les agents").

The said text is what the speaker actually uttered. The heard text is what \
the system transcribed.

Rules:
- Code-switching itself is NEVER an error. An English word kept as English \
is correct by definition here.
- Numbers, dates, times, prices, codes and URLs may be written correctly in \
more than one way: "14/03", "le 14 mars" and "quatorze mars" are the SAME \
content. Count a mismatch only when the value itself is wrong.
- Count as an error only: a wrong number or value, dropped content (said but \
absent), invented content (transcribed but never said), or a wrong meaning. \
Punctuation, capitalisation, accents and harmless rewording are not errors.

Answer with STRICT JSON only — no prose, no markdown:
{{"verdict": "...", "errors": ["..."]}}

"verdict" is exactly one of:
- "match" — the heard text says the same thing as the said text;
- "paraphrase" — same meaning, different wording, no factual error;
- "error" — at least one real error, each one listed in "errors" as a short \
description.

Said text:
<<<
{said}
>>>

Heard text:
<<<
{heard}
>>>
"""

# Outermost braces: models preface JSON with prose more often than not.
_JSON_OBJECT = re.compile(r"\{.*\}", re.DOTALL)


class JudgeError(RuntimeError):
    """The judge could not be asked, or its answer could not be understood.

    Raised, never swallowed into a fake verdict: the caller decides what a
    judge failure means (for the eval harness: record "judge_error" and move
    on — a trend signal that lies is worse than one that is absent).
    """


@dataclass
class JudgeResult:
    verdict: str  # "match" | "paraphrase" | "error"
    errors: list[str] = field(default_factory=list)
    model: str = ""


def judge_available() -> bool:
    """True when the environment names both an endpoint and a model.

    The harness gates on this so an unconfigured run makes no HTTP call at
    all — the judge is opt-in by construction.
    """
    return bool(os.environ.get("TUPARLES_JUDGE_BASE_URL")) and bool(
        os.environ.get("TUPARLES_JUDGE_MODEL")
    )


def judge_case(case: dict, hypothesis: str) -> JudgeResult:
    """Ask the judge to count real errors in one decoded hypothesis.

    `case` is a corpus case (its `text` is what was said); `hypothesis` is
    what the user would have seen. Network trouble, a malformed answer, an
    unknown verdict — all raise JudgeError; the caller decides what failure
    means.
    """
    base_url = os.environ.get("TUPARLES_JUDGE_BASE_URL", "").rstrip("/")
    model = os.environ.get("TUPARLES_JUDGE_MODEL", "")
    if not base_url or not model:
        raise JudgeError(
            "judge not configured: set TUPARLES_JUDGE_BASE_URL "
            "and TUPARLES_JUDGE_MODEL"
        )

    body = json.dumps(
        {
            "model": model,
            "temperature": 0,
            "messages": [
                {
                    "role": "user",
                    "content": _PROMPT.format(
                        said=case.get("text", ""), heard=hypothesis
                    ),
                }
            ],
        }
    ).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    api_key = os.environ.get("TUPARLES_JUDGE_API_KEY")
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload = None
    last_error: Exception | None = None
    for _ in range(2):  # one retry on a transient (5xx / connection) failure
        request = urllib.request.Request(
            f"{base_url}/chat/completions", data=body, headers=headers, method="POST"
        )
        try:
            with urllib.request.urlopen(request, timeout=_TIMEOUT) as response:
                payload = json.loads(response.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as error:
            if error.code < 500:
                raise JudgeError(
                    f"judge endpoint rejected the request: HTTP {error.code}"
                ) from error
            last_error = error
        except urllib.error.URLError as error:
            last_error = error
        except json.JSONDecodeError as error:
            raise JudgeError("judge endpoint returned a non-JSON HTTP body") from error
    if payload is None:
        raise JudgeError(
            f"judge endpoint unreachable (retried once): {last_error}"
        ) from last_error

    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as error:
        raise JudgeError(
            f"judge response has no message content: {str(payload)[:200]!r}"
        ) from error

    verdict, errors = _parse_verdict(content)
    return JudgeResult(verdict=verdict, errors=errors, model=model)


def _parse_verdict(content: str) -> tuple[str, list[str]]:
    """Extract {"verdict", "errors"} from whatever the model answered.

    Models wrap JSON in markdown fences or preface it with prose, so we strip
    the fences and take the outermost braces before parsing. An answer we
    cannot understand is a JudgeError, not a guess.
    """
    text = re.sub(r"```[a-z]*", "", content).strip()
    match = _JSON_OBJECT.search(text)
    if not match:
        raise JudgeError(f"no JSON object in judge answer: {content[:200]!r}")
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError as error:
        raise JudgeError(f"judge answer is not valid JSON: {content[:200]!r}") from error
    if not isinstance(data, dict):
        raise JudgeError(f"judge answer is not a JSON object: {content[:200]!r}")

    verdict = str(data.get("verdict", "")).strip().casefold()
    if verdict not in _VERDICTS:
        raise JudgeError(
            f"judge verdict {verdict!r} is none of {', '.join(_VERDICTS)}"
        )

    raw_errors = data.get("errors")
    if raw_errors is None or raw_errors == []:
        return verdict, []  # a clean verdict may legitimately omit errors
    if not isinstance(raw_errors, list):
        raise JudgeError("judge 'errors' is not a list")
    return verdict, [str(item) for item in raw_errors]
