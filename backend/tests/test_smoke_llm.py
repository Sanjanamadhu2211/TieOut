import subprocess
import sys
from pathlib import Path

from pydantic import SecretStr
from sqlalchemy.orm import Session
from test_agent import FakeToolbox

from agent.loop import run
from api.config import Settings
from llm.client import LLMClient

FAKE_LLM = Path(__file__).resolve().parents[2] / "infra" / "smoke" / "fake_llm.py"


def test_fake_llm_answers_through_the_agent_loop(tmp_path: Path) -> None:
    process = subprocess.Popen(
        [sys.executable, str(FAKE_LLM), "--host", "127.0.0.1", "--port", "0"],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        line = process.stdout.readline() if process.stdout is not None else ""
        port = int(line.strip().removeprefix("port="))
        settings = Settings(
            llm_base_url=f"http://127.0.0.1:{port}/v1",
            llm_api_key=SecretStr("fake"),
            llm_model="fake",
            llm_input_price_per_million=0.0,
            llm_output_price_per_million=0.0,
        )
        client = LLMClient(settings, cache_dir=tmp_path / "cache", backoff=0.0)
        result = run(
            Session(),
            client,
            "What was TCS revenue from operations?",
            FakeToolbox(Session()),
        )
    finally:
        process.terminate()
        process.wait(timeout=10)

    assert result.verdict == "answered"
    assert [call["tool"] for call in result.tool_calls] == ["get_facts"]
