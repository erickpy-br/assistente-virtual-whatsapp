"""Testes do webhook: proteções, menu, IA e fallback.

Nenhum teste chama o WAHA nem a Groq de verdade: o envio é fingido
(fixture `sent`) e a IA é substituída por um mock quando necessário.
"""

from unittest.mock import MagicMock

import pytest
import requests

from conftest import post_webhook, sent_text


@pytest.fixture(autouse=True)
def canal_waha(monkeypatch):
    # Estes testes são do canal WAHA (parte 2): o padrão agora é cloud.
    monkeypatch.setenv("CHANNEL", "waha")


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok", "channel": "waha"}


def test_hmac_invalido_e_rejeitado(client, sent):
    response = post_webhook(client, secret="segredo-errado")
    assert response.status_code == 401
    sent.assert_not_called()


def test_evento_ignorado(client, sent):
    response = post_webhook(client, event="session.status")
    assert response.status_code == 200
    assert response.get_json()["status"] == "ignored"
    sent.assert_not_called()


def test_mensagem_propria_e_ignorada(client, sent):
    # fromMe=True: mensagem enviada por nós mesmos; responder geraria loop.
    response = post_webhook(client, from_me=True)
    assert response.status_code == 200
    assert response.get_json()["status"] == "ignored"
    sent.assert_not_called()


@pytest.mark.parametrize("chat_id", ["123456@g.us", "status@broadcast"])
def test_grupo_e_broadcast_sao_ignorados(client, sent, chat_id):
    response = post_webhook(client, chat_id=chat_id)
    assert response.status_code == 200
    assert response.get_json()["status"] == "ignored"
    sent.assert_not_called()


@pytest.mark.parametrize(
    "body, trecho_esperado",
    [
        ("oi", "1 - Sobre a empresa"),
        ("1", "Empresa Teste:"),
        ("2", "horário de atendimento"),
        ("3", "Produtos e serviços:"),
        ("equipe", "encaminhar sua mensagem para a equipe"),
    ],
)
def test_menu_responde(client, sent, body, trecho_esperado):
    response = post_webhook(client, body=body)
    assert response.status_code == 200
    assert response.get_json()["status"] == "success"
    assert trecho_esperado in sent_text(sent)


def test_texto_livre_vai_para_a_ia(client, sent, monkeypatch):
    # A IA recebe o histórico já formatado (SQLite nosso) e o app mostra
    # "digitando..." — aqui fingimos o typing para ele não poluir a
    # captura do envio.
    monkeypatch.setenv("GROQ_API_KEY", "chave-falsa-de-teste")
    monkeypatch.setattr("app.start_typing", lambda *a: None)
    monkeypatch.setattr("app.stop_typing", lambda *a: None)
    fake_ai = MagicMock(return_value="Resposta gerada pela IA.")
    monkeypatch.setattr("app.ai_reply", fake_ai)

    response = post_webhook(client, body="vocês fazem entrega no sábado?")

    assert response.status_code == 200
    # Histórico agora é nosso (SQLite): primeira conversa = histórico vazio.
    fake_ai.assert_called_once_with(
        "vocês fazem entrega no sábado?", history_text=""
    )
    assert sent_text(sent) == "Resposta gerada pela IA."


def test_texto_livre_sem_chave_usa_fallback(client, sent, monkeypatch):
    # Sem GROQ_API_KEY, ai_reply devolve None e vale a resposta antiga.
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    response = post_webhook(client, body="vocês fazem entrega no sábado?")
    assert response.status_code == 200
    assert "Envie *oi*" in sent_text(sent)


def test_erro_da_ia_usa_fallback_sem_quebrar(client, sent, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "chave-falsa-de-teste")
    monkeypatch.setattr("app.start_typing", lambda *a: None)
    monkeypatch.setattr("app.stop_typing", lambda *a: None)
    fake_ai = MagicMock(side_effect=RuntimeError("Groq fora do ar"))
    monkeypatch.setattr("app.ai_reply", fake_ai)

    response = post_webhook(client, body="qual o prazo de entrega?")

    assert response.status_code == 200
    assert "Envie *oi*" in sent_text(sent)


def test_mensagem_duplicada_nao_responde_duas_vezes(client, sent):
    first = post_webhook(client, body="oi", message_id="msg-duplicada")
    second = post_webhook(client, body="oi", message_id="msg-duplicada")
    assert first.get_json()["status"] == "success"
    assert second.get_json()["status"] == "duplicate"
    assert sent.call_count == 1


def test_falha_de_envio_retorna_502_e_libera_retry(client, sent):
    sent.side_effect = requests.ConnectionError("WAHA fora do ar")
    response = post_webhook(client, body="oi", message_id="msg-falha")
    assert response.status_code == 502

    # Como o envio falhou, o ID é removido do banco: um reenvio do WAHA
    # com o mesmo ID deve ser processado de novo, não tratado como duplicado.
    sent.side_effect = None
    retry = post_webhook(client, body="oi", message_id="msg-falha")
    assert retry.get_json()["status"] == "success"
