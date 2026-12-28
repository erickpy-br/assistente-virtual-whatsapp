"""Configuração compartilhada dos testes.

Define as variáveis de ambiente ANTES de importar o app e aponta o banco
SQLite para uma pasta temporária, para os testes não sujarem o projeto.
"""

import hashlib
import hmac
import itertools
import json
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

# Garante que "import app" e "import services" funcionem rodando pytest
# de qualquer pasta.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("WEBHOOK_HMAC_SECRET", "segredo-de-teste")
os.environ.setdefault("COMPANY_NAME", "Empresa Teste")
os.environ.pop("GROQ_API_KEY", None)  # IA desligada por padrão nos testes

import app as app_module  # noqa: E402

_ids = itertools.count(1)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """Cliente HTTP de teste do Flask, com banco SQLite isolado."""
    monkeypatch.setattr(app_module, "DATA_DIR", tmp_path)
    monkeypatch.setattr(app_module, "DATABASE_PATH", tmp_path / "processed.sqlite3")
    flask_app = app_module.create_app()
    flask_app.config["TESTING"] = True
    return flask_app.test_client()


@pytest.fixture()
def sent(monkeypatch):
    """Finge o envio para o WAHA e guarda o que seria enviado."""
    mock_post = MagicMock()
    mock_post.return_value.raise_for_status.return_value = None
    monkeypatch.setattr("services.waha.requests.post", mock_post)
    return mock_post


def sent_text(mock_post) -> str:
    """Texto da última mensagem que o bot tentou enviar."""
    return mock_post.call_args.kwargs["json"]["text"]


def post_webhook(client, body="oi", chat_id="5511999999999@c.us", event="message",
                 from_me=False, secret="segredo-de-teste", message_id=None):
    """Monta um evento igual ao do WAHA, assinado com HMAC, e envia."""
    payload = {
        "event": event,
        "session": "default",
        "payload": {
            "id": message_id or f"msg-{next(_ids)}",
            "from": chat_id,
            "fromMe": from_me,
            "body": body,
        },
    }
    raw = json.dumps(payload).encode("utf-8")
    signature = hmac.new(secret.encode("utf-8"), raw, hashlib.sha512).hexdigest()
    return client.post(
        "/chatbot/webhook/",
        data=raw,
        content_type="application/json",
        headers={"X-Webhook-Hmac": signature},
    )
