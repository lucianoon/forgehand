"""Bedrock pilot contracts. All inference requests use a fake HTTP transport."""

from __future__ import annotations

import json

import httpx
import pytest
from pydantic import BaseModel, ValidationError

from app.api.container import build_provider_router
from app.infrastructure.settings import Settings
from app.providers.base import CompletionRequest, Message, ToolSpec
from app.providers.registry import ModelTier


MODEL = "test.bedrock-model"
BINDINGS = json.dumps({"2": {"provider_name": "bedrock", "model": MODEL}})
PRICING = json.dumps({MODEL: {"input_per_mtok": 2, "output_per_mtok": 4}})


def _settings(**overrides):
    config = {
        "llm_provider_backend": "bedrock",
        "bedrock_region": "us-east-1",
        "tier_bindings_json": BINDINGS,
        "judge_tier_bindings_json": "{}",
        "pricing_json": PRICING,
    }
    config.update(overrides)
    return Settings(_env_file=None, **config)


def test_bedrock_requires_explicit_region_model_and_price():
    for overrides in (
        {"bedrock_region": None},
        {"bedrock_region": "evil.example.com"},
        {"bedrock_region": "cn-north-1"},
        {"tier_bindings_json": "{}"},
        {"tier_bindings_json": '{"2":{"provider_name":"openai","model":"other"}}'},
        {"pricing_json": "{}"},
        {"judge_tier_bindings_json": '{"2":{"provider_name":"openrouter","model":"other"}}'},
    ):
        with pytest.raises(ValidationError):
            _settings(**overrides)


def test_bedrock_does_not_borrow_other_api_keys(monkeypatch):
    monkeypatch.delenv("AWS_BEARER_TOKEN_BEDROCK", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "not-bedrock")
    monkeypatch.setenv("OPENROUTER_API_KEY", "not-bedrock")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-bedrock")
    with pytest.raises(ValueError, match="AWS_BEARER_TOKEN_BEDROCK"):
        build_provider_router(_settings())


@pytest.mark.asyncio
async def test_bedrock_uses_aws_endpoint_and_preserves_metering(monkeypatch):
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "fake-temporary-key")
    seen = {}
    original_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["Authorization"]
        seen["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "model": MODEL,
                "choices": [
                    {"message": {"content": '{"ok":true}'}, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    def fake_client(**kwargs):
        return original_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", fake_client)

    class Out(BaseModel):
        ok: bool

    router = build_provider_router(_settings())
    result = await router.complete(
        ModelTier.STANDARD,
        CompletionRequest(
            model="ignored",
            messages=[Message(role="user", content="test")],
            response_schema=Out,
        ),
    )
    assert seen["url"] == (
        "https://bedrock-runtime.us-east-1.amazonaws.com/openai/v1/chat/completions"
    )
    assert seen["auth"] == "Bearer fake-temporary-key"
    assert seen["payload"]["model"] == MODEL
    assert "provider" not in seen["payload"]
    assert "plugins" not in seen["payload"]
    assert "store" not in seen["payload"]
    assert result.provider == "bedrock"
    assert result.parse_as(Out).ok
    assert result.usage.total_tokens == 15
    assert result.cost_usd == pytest.approx(0.00004)


@pytest.mark.asyncio
async def test_bedrock_structured_tool_call_is_validated():
    class Out(BaseModel):
        ok: bool

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert payload["tool_choice"]["function"]["name"] == "emit_structured_output"
        return httpx.Response(
            200,
            json={
                "model": MODEL,
                "choices": [{
                    "message": {"tool_calls": [{
                        "id": "final",
                        "type": "function",
                        "function": {
                            "name": "emit_structured_output",
                            "arguments": '{"ok":true}',
                        },
                    }]},
                    "finish_reason": "tool_calls",
                }],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2},
            },
        )

    async with httpx.AsyncClient(
        base_url="https://bedrock-runtime.us-east-1.amazonaws.com/openai",
        transport=httpx.MockTransport(handler),
    ) as client:
        router = build_provider_router(_settings(), bedrock_client=client)
        result = await router.complete(
            ModelTier.STANDARD,
            CompletionRequest(
                model="ignored",
                messages=[Message(role="user", content="test")],
                response_schema=Out,
                tools=[ToolSpec(name="read_file", description="Read a file")],
                force_final=True,
            ),
        )
    assert result.parse_as(Out).ok
    assert not result.tool_calls
