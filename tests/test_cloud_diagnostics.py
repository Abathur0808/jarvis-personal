import asyncio
import sqlite3
import httpx
import pytest
from backend.api.cloud_diagnostics import classify
from backend.brain.providers.ollama import ProviderError

@pytest.mark.parametrize("status, code", [(429,"quota"),(401,"provider_auth"),(503,"provider_http")])
def test_classifies_wrapped_status(status,code):
    req = httpx.Request("POST","https://example.test")
    try:
        try:
            raise httpx.HTTPStatusError("private",request=req,response=httpx.Response(status,request=req))
        except httpx.HTTPStatusError as exc:
            raise ProviderError("private detail") from exc
    except ProviderError as exc:
        assert classify(exc) == (code,status)

def test_other_errors():
    assert classify(asyncio.TimeoutError()) == ("timeout",None)
    assert classify(sqlite3.OperationalError("private path")) == ("storage",None)
    assert classify(ValueError("private")) == ("internal",None)
