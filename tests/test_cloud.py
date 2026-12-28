"""Testes da versão OFICIAL (Cloud API da Meta), sem rede.

A Graph API é fingida com mock (fixture `cloud_sent`): conferimos os
payloads que SERIAM enviados para a Meta, a assinatura do webhook, a
janela de 24h, o dedupe por wamid e o histórico próprio em SQLite.
Meta/Groq/Hugging Face ao vivo NÃO são exercitados aqui (ver README).
"""

import time
from unittest.mock import MagicMock

import pytest
import requests

from conftest import cloud_message, cloud_payloads, cloud_texts, post_cloud
from services import cloud, history


@pytest.fixture(autouse=True)
def canal_cloud(monkeypatch):
    monkeypatch.setenv("CHANNEL", "cloud")
    monkeypatch.delenv("REOPEN_TEMPLATE_NAME", raising=False)


# ---------------------------------------------------------- verificação GET
def test_verificacao_get_ok_devolve_challenge(client):
    response = client.get(
        "/webhook/cloud",
        query_string={
            "hub.mode": "subscribe",
            "hub.verify_token": "verify-token-de-teste",
            "hub.challenge": "1234567890",
        },
    )
    assert response.status_code == 200
    assert response.get_data(as_text=True) == "1234567890"


@pytest.mark.parametrize(
    "params",
    [
        {"hub.mode": "subscribe", "hub.verify_token": "errado", "hub.challenge": "1"},
        {"hub.mode": "unsubscribe", "hub.verify_token": "verify-token-de-teste", "hub.challenge": "1"},
        {"hub.verify_token": "verify-token-de-teste", "hub.challenge": "1"},
    ],
)
def test_verificacao_get_errada_da_403(client, params):
    assert client.get("/webhook/cloud", query_string=params).status_code == 403


# --------------------------------------------------------------- assinatura
def test_assinatura_invalida_da_403_e_nao_processa(client, cloud_sent):
    response = post_cloud(client, [cloud_message("oi")], secret="secret-errado")
    assert response.status_code == 403
    cloud_sent.assert_not_called()


def test_assinatura_ausente_da_403(client, cloud_sent):
    response = post_cloud(client, [cloud_message("oi")], sign=False)
    assert response.status_code == 403
    cloud_sent.assert_not_called()


def test_sem_app_secret_rejeita_tudo(client, cloud_sent, monkeypatch):
    # Fail-closed: sem META_APP_SECRET, nem assinatura "certa" passa.
    monkeypatch.delenv("META_APP_SECRET", raising=False)
    response = post_cloud(client, [cloud_message("oi")])
    assert response.status_code == 403
    cloud_sent.assert_not_called()


# ------------------------------------------------------------------- menu
@pytest.mark.parametrize(
    "body, trecho",
    [
        ("oi", "1 - Sobre a empresa"),
        ("1", "Empresa Teste:"),
        ("2", "horário de atendimento"),
        ("3", "Produtos e serviços:"),
        ("equipe", "encaminhar sua mensagem para a equipe"),
    ],
)
def test_texto_de_menu_responde_pela_cloud(client, cloud_sent, body, trecho):
    response = post_cloud(client, [cloud_message(body)])
    assert response.status_code == 200
    textos = cloud_texts(cloud_sent)
    assert len(textos) == 1 and trecho in textos[0]
    # Menu não usa IA nem typing, mas marca como lida.
    payloads = cloud_payloads(cloud_sent)
    assert any(p.get("status") == "read" and "typing_indicator" not in p for p in payloads)


def test_payload_de_envio_texto_esta_no_formato_oficial(client, cloud_sent):
    post_cloud(client, [cloud_message("oi")])
    envio = [p for p in cloud_payloads(cloud_sent) if p.get("type") == "text"][0]
    assert envio["messaging_product"] == "whatsapp"
    assert envio["to"] == "5511999999999"
    assert "body" in envio["text"]
    url = cloud_sent.call_args_list[-1].args[0]
    assert url == "https://graph.facebook.com/v27.0/1234567890/messages"
    headers = cloud_sent.call_args_list[-1].kwargs["headers"]
    assert headers["Authorization"] == "Bearer token-falso-de-teste"


# ------------------------------------------------------- IA + RAG + memória
def test_texto_livre_vai_para_ia_com_historico_sqlite(client, cloud_sent, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "chave-falsa-de-teste")
    fake_ai = MagicMock(return_value="Entregamos no sábado até às 14h.")
    monkeypatch.setattr("app.ai_reply", fake_ai)

    # Primeira conversa: menu (grava cliente+bot no histórico).
    post_cloud(client, [cloud_message("oi")])
    # Segunda: texto livre enxerga a primeira no histórico, sem repetir a atual.
    post_cloud(client, [cloud_message("vocês entregam no sábado?")])

    fake_ai.assert_called_once()
    args, kwargs = fake_ai.call_args
    assert args[0] == "vocês entregam no sábado?"
    assert "Cliente: oi" in kwargs["history_text"]
    assert "Atendente:" in kwargs["history_text"]
    assert "sábado?" not in kwargs["history_text"]  # pergunta atual não se repete
    assert cloud_texts(cloud_sent)[-1] == "Entregamos no sábado até às 14h."
    # Antes da IA: read + typing_indicator (o "digitando..." oficial).
    payloads = cloud_payloads(cloud_sent)
    assert any(p.get("typing_indicator") == {"type": "text"} for p in payloads)


def test_prompt_recebe_rag_e_historico_sqlite(client, cloud_sent, monkeypatch, tmp_path):
    # IA de verdade substituída por modelo falso: prova que contexto do
    # RAG + histórico do SQLite entram juntos no prompt (como na parte 2).
    from langchain_core.messages import AIMessage
    from langchain_core.runnables import RunnableLambda

    from services import bot as bot_module

    captured = {}

    def responder(prompt):
        captured["prompt"] = prompt.to_string()
        return AIMessage(content="Resposta da IA falsa.")

    monkeypatch.setenv("GROQ_API_KEY", "chave-falsa-de-teste")
    monkeypatch.setattr(
        "langchain_groq.ChatGroq", lambda **kwargs: RunnableLambda(responder)
    )
    monkeypatch.setattr(
        bot_module,
        "retrieve_context",
        lambda q: "[trecho de faq.txt]\nEntrega no sábado até 14h.",
    )
    history.record_message("5511999999999", "cliente", "vocês entregam?")
    history.record_message("5511999999999", "bot", "Entregamos sim.")

    post_cloud(client, [cloud_message("e no sábado?")])

    assert "Entrega no sábado até 14h." in captured["prompt"]
    assert "Cliente: vocês entregam?" in captured["prompt"]
    assert "e no sábado?" in captured["prompt"]
    assert cloud_texts(cloud_sent)[-1] == "Resposta da IA falsa."


def test_texto_livre_sem_groq_usa_fallback(client, cloud_sent, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    post_cloud(client, [cloud_message("vocês entregam no sábado?")])
    assert "Envie *oi*" in cloud_texts(cloud_sent)[-1]


def test_erro_da_ia_usa_fallback_sem_quebrar(client, cloud_sent, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "chave-falsa-de-teste")
    monkeypatch.setattr(
        "app.ai_reply", MagicMock(side_effect=RuntimeError("Groq fora do ar"))
    )
    response = post_cloud(client, [cloud_message("qual o prazo?")])
    assert response.status_code == 200
    assert "Envie *oi*" in cloud_texts(cloud_sent)[-1]


# ------------------------------------------------- statuses / não-texto / lote
def test_statuses_sao_ignorados_com_200(client, cloud_sent):
    statuses = [{"id": "wamid.X", "status": "delivered", "recipient_id": "5511999999999"}]
    response = post_cloud(client, messages=None, statuses=statuses)
    assert response.status_code == 200
    cloud_sent.assert_not_called()


@pytest.mark.parametrize("msg_type", ["audio", "image", "document", "sticker"])
def test_nao_texto_recebe_resposta_educada(client, cloud_sent, msg_type):
    response = post_cloud(client, [cloud_message(msg_type=msg_type)])
    assert response.status_code == 200
    assert "apenas texto" in cloud_texts(cloud_sent)[-1]


def test_nao_texto_resposta_configuravel(client, cloud_sent, monkeypatch):
    monkeypatch.setenv("NON_TEXT_REPLY", "Manda por escrito, por favor :)")
    post_cloud(client, [cloud_message(msg_type="audio")])
    assert cloud_texts(cloud_sent)[-1] == "Manda por escrito, por favor :)"


def test_reacao_e_ignorada_sem_resposta(client, cloud_sent):
    post_cloud(client, [cloud_message(msg_type="reaction")])
    cloud_sent.assert_not_called()


def test_varias_mensagens_no_mesmo_payload(client, cloud_sent):
    messages = [cloud_message("oi"), cloud_message("2")]
    response = post_cloud(client, messages)
    assert response.status_code == 200
    textos = cloud_texts(cloud_sent)
    assert len(textos) == 2
    assert "1 - Sobre a empresa" in textos[0]
    assert "horário de atendimento" in textos[1]


def test_botao_interativo_vira_texto(client, cloud_sent):
    message = cloud_message(msg_type="interactive")
    message["interactive"] = {
        "type": "button_reply",
        "button_reply": {"id": "op2", "title": "2"},
    }
    post_cloud(client, [message])
    assert "horário de atendimento" in cloud_texts(cloud_sent)[-1]


# ------------------------------------------------------------------- dedupe
def test_reentrega_do_mesmo_wamid_nao_responde_duas_vezes(client, cloud_sent):
    message = cloud_message("oi", message_id="wamid.DUPLICADA")
    assert post_cloud(client, [message]).status_code == 200
    assert post_cloud(client, [message]).status_code == 200
    assert len(cloud_texts(cloud_sent)) == 1


def test_falha_de_envio_nao_quebra_webhook_e_libera_retry(client, cloud_sent):
    message = cloud_message("oi", message_id="wamid.FALHA")
    cloud_sent.side_effect = requests.ConnectionError("Graph API fora do ar")
    response = post_cloud(client, [message])
    # 200 mesmo com falha: erro aqui faria a Meta reentregar por dias.
    assert response.status_code == 200

    cloud_sent.side_effect = None
    cloud_sent.reset_mock()
    # Dedupe liberado: se a Meta reentregar, processa de novo (e o
    # histórico não duplica a mensagem do cliente).
    assert post_cloud(client, [message]).status_code == 200
    assert len(cloud_texts(cloud_sent)) == 1
    historico = history.recent_history_text("5511999999999")
    assert historico.count("Cliente: oi") == 1


def test_erro_http_da_graph_nao_quebra(client, cloud_sent):
    erro = requests.HTTPError("401 Unauthorized")
    erro.response = MagicMock(text='{"error":{"code":190,"message":"token expirado"}}')
    cloud_sent.side_effect = erro
    response = post_cloud(client, [cloud_message("oi")])
    assert response.status_code == 200


# ------------------------------------------------------------- template/janela
def test_send_template_monta_payload_oficial(cloud_sent):
    assert cloud.send_template(
        "5511999999999", "confirmacao_pedido", language="pt_BR", params=["Ana", "1234"]
    ) is True
    payload = cloud_payloads(cloud_sent)[-1]
    assert payload == {
        "messaging_product": "whatsapp",
        "to": "5511999999999",
        "type": "template",
        "template": {
            "name": "confirmacao_pedido",
            "language": {"code": "pt_BR"},
            "components": [
                {
                    "type": "body",
                    "parameters": [
                        {"type": "text", "text": "Ana"},
                        {"type": "text", "text": "1234"},
                    ],
                }
            ],
        },
    }


def test_send_template_sem_parametros(cloud_sent):
    assert cloud.send_template("5511999999999", "hello_world", language="en_US") is True
    payload = cloud_payloads(cloud_sent)[-1]
    assert "components" not in payload["template"]


def test_janela_aberta_envia_texto_livre(client, cloud_sent):
    history.record_message("5511999999999", "cliente", "oi")
    assert history.is_window_open("5511999999999") is True
    assert cloud.send_text("5511999999999", "Olá!") is True
    assert cloud_texts(cloud_sent) == ["Olá!"]


def test_janela_fechada_nao_envia_texto_livre(client, cloud_sent):
    # Cliente escreveu há 25h: janela fechada, sem template configurado.
    history.record_message(
        "5511999999999", "cliente", "oi", created_at=time.time() - 25 * 3600
    )
    assert history.is_window_open("5511999999999") is False
    assert cloud.send_text("5511999999999", "Olá!") is False
    cloud_sent.assert_not_called()


def test_numero_que_nunca_escreveu_tem_janela_fechada(client, cloud_sent):
    assert history.is_window_open("5511888888888") is False
    assert cloud.send_text("5511888888888", "Olá!") is False
    cloud_sent.assert_not_called()


def test_janela_fechada_com_template_de_reabertura(client, cloud_sent, monkeypatch):
    monkeypatch.setenv("REOPEN_TEMPLATE_NAME", "retomada_atendimento")
    monkeypatch.setenv("REOPEN_TEMPLATE_LANGUAGE", "pt_BR")
    history.record_message(
        "5511999999999", "cliente", "oi", created_at=time.time() - 48 * 3600
    )
    assert cloud.send_text("5511999999999", "texto livre que não vai") is True
    payload = cloud_payloads(cloud_sent)[-1]
    assert payload["type"] == "template"
    assert payload["template"]["name"] == "retomada_atendimento"
    assert cloud_texts(cloud_sent) == []  # texto livre NÃO foi enviado


def test_mark_read_com_typing_e_best_effort(cloud_sent):
    assert cloud.mark_read("wamid.ABC", typing=True) is True
    payload = cloud_payloads(cloud_sent)[-1]
    assert payload["status"] == "read"
    assert payload["message_id"] == "wamid.ABC"
    assert payload["typing_indicator"] == {"type": "text"}

    cloud_sent.side_effect = requests.ConnectionError("fora do ar")
    assert cloud.mark_read("wamid.ABC", typing=True) is False  # não levanta


# ---------------------------------------------------------------- histórico
def test_historico_sqlite_ordem_limite_e_formato(client):
    for i in range(12):
        history.record_message("5511", "cliente", f"pergunta {i}")
        history.record_message("5511", "bot", f"resposta {i}")
    texto = history.recent_history_text("5511", limit=4)
    assert texto == (
        "Cliente: pergunta 10\nAtendente: resposta 10\n"
        "Cliente: pergunta 11\nAtendente: resposta 11"
    )


def test_historico_separado_por_numero(client):
    history.record_message("5511", "cliente", "sou o um")
    history.record_message("5522", "cliente", "sou o dois")
    assert "sou o um" in history.recent_history_text("5511")
    assert "sou o um" not in history.recent_history_text("5522")


# -------------------------------------------------------------------- canais
def test_rota_waha_desligada_no_modo_cloud(client, sent):
    from conftest import post_webhook

    assert post_webhook(client, body="oi").status_code == 404
    sent.assert_not_called()


def test_rota_cloud_desligada_no_modo_waha(client, cloud_sent, monkeypatch):
    monkeypatch.setenv("CHANNEL", "waha")
    assert post_cloud(client, [cloud_message("oi")]).status_code == 404
    assert client.get(
        "/webhook/cloud",
        query_string={
            "hub.mode": "subscribe",
            "hub.verify_token": "verify-token-de-teste",
            "hub.challenge": "1",
        },
    ).status_code == 403
    cloud_sent.assert_not_called()


def test_parse_ignora_payload_estranho():
    assert cloud.parse_webhook({}) == []
    assert cloud.parse_webhook({"entry": [{"changes": [{"value": {"statuses": [{}]}}]}]}) == []
    assert cloud.parse_webhook("não é dict") == []
