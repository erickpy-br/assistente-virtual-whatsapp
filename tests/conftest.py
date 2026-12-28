"""Configuração compartilhada dos testes.

Define as variáveis de ambiente ANTES de importar o app e aponta os
bancos SQLite (dedupe + histórico) para uma pasta temporária, para os
testes não sujarem o projeto. Nenhum teste chama a Meta, o WAHA ou a
Groq de verdade: todo envio é fingido com mock.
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

os.environ.setdefault("CHANNEL", "cloud")
os.environ.setdefault("WEBHOOK_HMAC_SECRET", "segredo-de-teste")
os.environ.setdefault("COMPANY_NAME", "Empresa Teste")
os.environ.setdefault("META_ACCESS_TOKEN", "token-falso-de-teste")
os.environ.setdefault("META_PHONE_NUMBER_ID", "1234567890")
os.environ.setdefault("META_WABA_ID", "0987654321")
os.environ.setdefault("META_VERIFY_TOKEN", "verify-token-de-teste")
os.environ.setdefault("META_APP_SECRET", "app-secret-de-teste")
os.environ.setdefault("GRAPH_API_VERSION", "v27.0")
os.environ.pop("GROQ_API_KEY", None)  # IA desligada por padrão nos testes
os.environ.pop("REOPEN_TEMPLATE_NAME", None)

import app as app_module  # noqa: E402

_ids = itertools.count(1)


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """Cliente HTTP de teste do Flask, com SQLite isolado em tmp_path."""
    monkeypatch.setattr(app_module, "DATA_DIR", tmp_path)
    monkeypatch.setattr(app_module, "DATABASE_PATH", tmp_path / "processed.sqlite3")
    # services/history.py lê DATA_DIR do ambiente a cada chamada.
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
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


@pytest.fixture()
def cloud_sent(monkeypatch):
    """Finge as chamadas à Graph API e guarda os payloads enviados."""
    mock_post = MagicMock()
    mock_post.return_value.raise_for_status.return_value = None
    monkeypatch.setattr("services.cloud.requests.post", mock_post)
    return mock_post


def sent_text(mock_post) -> str:
    """Texto da última mensagem que o bot tentou enviar pelo WAHA."""
    return mock_post.call_args.kwargs["json"]["text"]


def cloud_payloads(mock_post) -> list[dict]:
    """Todos os payloads que o bot mandou para a Graph API (na ordem)."""
    return [call.kwargs["json"] for call in mock_post.call_args_list]


def cloud_texts(mock_post) -> list[str]:
    """Só os textos livres enviados pela Cloud API (sem read/typing)."""
    return [
        payload["text"]["body"]
        for payload in cloud_payloads(mock_post)
        if payload.get("type") == "text"
    ]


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


def cloud_message(body="oi", sender="5511999999999", message_id=None, msg_type="text"):
    """Uma mensagem no formato oficial da Meta (value.messages[])."""
    message = {
        "from": sender,
        "id": message_id or f"wamid.T{next(_ids)}",
        "timestamp": "1767000000",
        "type": msg_type,
    }
    if msg_type == "text":
        message["text"] = {"body": body}
    elif msg_type in {"audio", "image", "document", "video", "sticker"}:
        message[msg_type] = {"id": "media-id-falso"}
    return message


def post_cloud(client, messages=None, statuses=None, secret="app-secret-de-teste",
               sign=True):
    """Monta o payload oficial da Meta, assina (X-Hub-Signature-256) e envia."""
    value = {
        "messaging_product": "whatsapp",
        "metadata": {"phone_number_id": "1234567890"},
    }
    if messages is not None:
        value["messages"] = messages
    if statuses is not None:
        value["statuses"] = statuses
    payload = {
        "object": "whatsapp_business_account",
        "entry": [{"id": "0987654321", "changes": [{"field": "messages", "value": value}]}],
    }
    raw = json.dumps(payload).encode("utf-8")
    headers = {}
    if sign:
        signature = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
        headers["X-Hub-Signature-256"] = f"sha256={signature}"
    return client.post(
        "/webhook/cloud", data=raw, content_type="application/json", headers=headers
    )
