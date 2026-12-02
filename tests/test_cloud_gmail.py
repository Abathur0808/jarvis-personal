from types import SimpleNamespace
from pathlib import Path
from cryptography.fernet import Fernet
import pytest
from fastapi import HTTPException
from backend.api.cloud_gmail import Gmail, same_account

def test_encrypted_credential_storage(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_GMAIL_KEY", Fernet.generate_key().decode())
    settings = SimpleNamespace(data_dir=tmp_path)
    service = Gmail(SimpleNamespace(core=SimpleNamespace(state=SimpleNamespace(settings=settings))))
    uid = "g_" + "a"*64
    service.save(uid, "example-refresh-token")
    assert service.load(uid) == "example-refresh-token"
    assert b"example-refresh-token" not in service.path(uid).read_bytes()
    assert service.path(uid).stat().st_mode & 0o777 == 0o600
    with pytest.raises(HTTPException):
        service.load("g_"+"b"*64)

def test_same_account():
    user = {"google_sub":"123","email":"a@example.test"}
    claims = {"sub":"123","email":"A@example.test","email_verified":True,"nonce":"n"}
    assert same_account(claims,user,"n")
    assert not same_account(claims,user,"different")
    assert not same_account({**claims,"sub":"456"},user,"n")
