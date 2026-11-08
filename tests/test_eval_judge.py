"""Unit tests for the LLM judge — a canned local endpoint, no real network.

The judge is a report-only trend signal, so its failure modes matter more
than its happy path: a swallowed failure would surface in the eval report as
a fake verdict. Here we pin the parsing corners against a one-response
OpenAI-shaped server on an ephemeral port, and pin the opt-in behaviour
(no env, no call). Hermetic and fast by construction.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from tuparles.eval_judge import JudgeError, judge_available, judge_case

CASE = {"id": "date", "text": "on se voit le 14 mars", "must_contain": ["14 mars"]}


class _FakeJudge:
    """One canned /chat/completions response on an ephemeral loopback port."""

    def __init__(self, content: str = "", status: int = 200):
        self.content = content
        self.status = status
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                outer.requests.append(
                    {
                        "auth": self.headers.get("Authorization"),
                        "body": json.loads(self.rfile.read(length) or b"{}"),
                    }
                )
                payload = json.dumps(
                    {"choices": [{"message": {"content": outer.content}}]}
                ).encode("utf-8")
                self.send_response(outer.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass  # keep the pytest output clean

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}/v1"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def configure(monkeypatch):
    servers = []

    def _configure(server: _FakeJudge, *, api_key: str | None = None):
        servers.append(server)
        monkeypatch.setenv("TUPARLES_JUDGE_BASE_URL", server.url)
        monkeypatch.setenv("TUPARLES_JUDGE_MODEL", "judge-test")
        if api_key is None:
            monkeypatch.delenv("TUPARLES_JUDGE_API_KEY", raising=False)
        else:
            monkeypatch.setenv("TUPARLES_JUDGE_API_KEY", api_key)

    yield _configure
    for server in servers:
        server.stop()


def test_judge_available_requires_both_env_vars(monkeypatch):
    monkeypatch.delenv("TUPARLES_JUDGE_BASE_URL", raising=False)
    monkeypatch.delenv("TUPARLES_JUDGE_MODEL", raising=False)
    assert not judge_available()
    monkeypatch.setenv("TUPARLES_JUDGE_BASE_URL", "http://127.0.0.1:9/v1")
    assert not judge_available()
    monkeypatch.setenv("TUPARLES_JUDGE_MODEL", "judge-test")
    assert judge_available()


def test_env_unset_means_no_http_call(monkeypatch):
    monkeypatch.delenv("TUPARLES_JUDGE_BASE_URL", raising=False)
    monkeypatch.delenv("TUPARLES_JUDGE_MODEL", raising=False)
    server = _FakeJudge(content='{"verdict": "match", "errors": []}')
    try:
        with pytest.raises(JudgeError):
            judge_case(CASE, "on se voit le quatorze mars")
        assert server.requests == []  # the live server was never reached
    finally:
        server.stop()


def test_judge_happy_path(configure):
    configure(
        _FakeJudge(content='{"verdict": "paraphrase", "errors": ["une rewording"]}')
    )
    result = judge_case(CASE, "on se voit le quatorze du mois")
    assert result.verdict == "paraphrase"
    assert result.errors == ["une rewording"]
    assert result.model == "judge-test"


def test_judge_sends_case_text_and_bearer_only_when_keyed(configure):
    server = _FakeJudge(content='{"verdict": "match", "errors": []}')
    configure(server, api_key="sekrit")
    judge_case(CASE, "on se voit le 14 mars")
    assert server.requests[0]["body"]["model"] == "judge-test"
    prompt = server.requests[0]["body"]["messages"][0]["content"]
    assert CASE["text"] in prompt
    assert "on se voit le 14 mars" in prompt
    assert server.requests[0]["auth"] == "Bearer sekrit"

    server2 = _FakeJudge(content='{"verdict": "match", "errors": []}')
    configure(server2)  # no API key
    judge_case(CASE, "on se voit le 14 mars")
    assert server2.requests[0]["auth"] is None


def test_judge_tolerates_fenced_json(configure):
    configure(
        _FakeJudge(
            content=(
                "Here is my assessment:\n"
                "```json\n"
                '{"verdict": "match", "errors": []}\n'
                "```"
            )
        )
    )
    result = judge_case(CASE, "on se voit le 14 mars")
    assert result.verdict == "match"
    assert result.errors == []


def test_judge_missing_or_empty_errors_tolerated(configure):
    configure(_FakeJudge(content='{"verdict": "match"}'))
    assert judge_case(CASE, "on se voit le 14 mars").errors == []
    configure(_FakeJudge(content='{"verdict": "match", "errors": []}'))
    assert judge_case(CASE, "on se voit le 14 mars").errors == []


def test_judge_unparseable_content_raises(configure):
    configure(_FakeJudge(content="I think it is mostly fine, no real errors."))
    with pytest.raises(JudgeError):
        judge_case(CASE, "on se voit le 14 mars")


def test_judge_unknown_verdict_raises(configure):
    configure(_FakeJudge(content='{"verdict": "close-enough", "errors": []}'))
    with pytest.raises(JudgeError):
        judge_case(CASE, "on se voit le 14 mars")


def test_judge_transient_http_error_retries_once_then_raises(configure):
    server = _FakeJudge(status=500)
    configure(server)
    with pytest.raises(JudgeError):
        judge_case(CASE, "on se voit le 14 mars")
    assert len(server.requests) == 2  # the single retry happened
