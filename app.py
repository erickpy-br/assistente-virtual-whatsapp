"""Aplicação Flask do assistente: um cérebro, dois canais (cloud | waha).

CHANNEL no .env escolhe a "tomada" (padrão: cloud, a API oficial da
Meta). Só a rota do canal escolhido fica ativa — um número, um canal;
misturar os dois no mesmo número só gera confusão e resposta duplicada.

- CHANNEL=cloud (oficial): GET/POST /webhook/cloud
  GET é a verificação que a Meta faz ao cadastrar o webhook
  (hub.mode/hub.verify_token/hub.challenge). POST traz as mensagens,
  assinado com X-Hub-Signature-256. Respondemos 200 rápido depois de
  aceitar: se respondermos erro, a Meta reentrega o evento por dias.
  Assinatura inválida é a exceção: 403 e nada é processado.
- CHANNEL=waha (não oficial, parte 2): POST /chatbot/webhook/
  Mesmo comportamento da parte 2 (HMAC SHA-512, filtros, dedupe).

O cérebro é idêntico nos dois: menu por palavras-chave (oi/1/2/3/equipe);
texto livre vai para a IA (Groq + RAG + histórico) mostrando
"digitando..." enquanto ela pensa; sem IA ou com erro dela, fallback.
O histórico agora é nosso (SQLite, services/history.py) nos dois canais:
na Cloud API não existe busca de histórico, então unificamos — uma regra
só, mais simples de ensinar e testar.

Dedupe: cada mensagem tem um ID único (wamid na Meta, id no WAHA).
Gravamos o ID no SQLite antes de responder; reentrega do mesmo ID não
responde duas vezes. Se o envio da resposta falhar, apagamos o ID para
liberar um eventual retry (no WAHA respondemos 502 para ele reentregar;
na Meta respondemos 200 mesmo assim, para não gerar reentrega infinita
— o ID liberado só ajuda se ela reentregar por outro motivo, e o
histórico não duplica porque também é gravado por message_id).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import sqlite3
from pathlib import Path

import requests
from flask import Flask, jsonify, request

from services import cloud
from services.bot import ai_reply
from services.history import recent_history_text, record_message
from services.menu import FALLBACK_REPLY, get_setting, menu_reply
from services.waha import send_text as waha_send_text
from services.waha import start_typing, stop_typing

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper())
logger = logging.getLogger("wpp_bot")

DATA_DIR = Path(os.getenv("DATA_DIR", str(Path(__file__).parent / "data")))
DATABASE_PATH = DATA_DIR / "processed_messages.sqlite3"

# Resposta para áudio/imagem/etc. na Cloud API: o bot só entende texto
# (por enquanto). Configurável no .env; só é enviada dentro da janela
# de 24h — o que sempre vale aqui, pois o cliente acabou de escrever.
DEFAULT_NON_TEXT_REPLY = (
    "Recebi sua mensagem, mas por aqui consigo responder apenas texto. "
    "Pode escrever sua dúvida? Envie *oi* para ver as opções."
)


def channel() -> str:
    """Canal ativo: 'cloud' (oficial, padrão) ou 'waha' (parte 2)."""
    value = os.getenv("CHANNEL", "cloud").strip().lower()
    if value not in {"cloud", "waha"}:
        logger.warning("CHANNEL=%r inválido no .env; usando 'cloud'", value)
        return "cloud"
    return value


def get_db() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE_PATH, timeout=10)
    connection.execute(
        "CREATE TABLE IF NOT EXISTS processed_messages ("
        "message_id TEXT PRIMARY KEY, status TEXT NOT NULL DEFAULT 'processing')"
    )
    return connection


def claim_message(message_id: str) -> bool:
    """True se é a primeira vez que vemos este ID (e já fica reservado)."""
    db = get_db()
    try:
        cursor = db.execute(
            "INSERT OR IGNORE INTO processed_messages (message_id) VALUES (?)",
            (message_id,),
        )
        db.commit()
        return cursor.rowcount > 0
    finally:
        db.close()


def finish_message(message_id: str, sent: bool) -> None:
    """Marca como enviada, ou libera o ID para retry se o envio falhou."""
    db = get_db()
    try:
        if sent:
            db.execute(
                "UPDATE processed_messages SET status = 'sent' WHERE message_id = ?",
                (message_id,),
            )
        else:
            db.execute(
                "DELETE FROM processed_messages WHERE message_id = ?", (message_id,)
            )
        db.commit()
    finally:
        db.close()


def build_reply(message: str, history_text: str = "", before_ai=None) -> str:
    """Resposta final para uma mensagem: menu, IA ou fallback.

    Menu responde direto, sem IA. Texto livre vai para a IA (com RAG e
    histórico) — `before_ai` é o gancho de cada canal para mostrar
    "digitando..." só nesse caminho (e só quando a IA está ligada; sem
    GROQ_API_KEY cai no fallback sem fingir que está digitando).
    """
    reply = menu_reply(message)
    if reply is not None:
        return reply
    if not os.getenv("GROQ_API_KEY", "").strip():
        return FALLBACK_REPLY
    if before_ai is not None:
        before_ai()
    try:
        reply = ai_reply(message, history_text=history_text)
    except Exception:
        # IA fora do ar, chave inválida, limite estourado... nada disso pode
        # derrubar o webhook: o cliente recebe o fallback e o erro fica no log.
        logger.exception("Falha ao gerar resposta com a IA; usando fallback")
        reply = None
    return reply or FALLBACK_REPLY


def verify_waha_signature(raw_body: bytes, signature: str) -> bool:
    secret = os.getenv("WEBHOOK_HMAC_SECRET", "").strip()
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected, signature.strip().lower())


def create_app() -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 3 * 1024 * 1024  # payload da Meta vai até ~3 MB

    @app.get("/health")
    def health():
        return jsonify({"status": "ok", "channel": channel()}), 200

    # ------------------------------------------------------------------
    # Canal OFICIAL: WhatsApp Cloud API da Meta
    # ------------------------------------------------------------------
    @app.get("/webhook/cloud")
    def cloud_verify():
        """Verificação do webhook: a Meta pergunta, nós devolvemos o challenge."""
        mode = request.args.get("hub.mode", "")
        token = request.args.get("hub.verify_token", "")
        challenge = request.args.get("hub.challenge", "")
        expected = os.getenv("META_VERIFY_TOKEN", "").strip()
        if (
            channel() == "cloud"
            and mode == "subscribe"
            and expected
            and hmac.compare_digest(token, expected)
        ):
            return challenge, 200, {"Content-Type": "text/plain"}
        logger.warning("Verificação do webhook da Meta recusada (mode/token/canal)")
        return jsonify({"error": "verification failed"}), 403

    @app.post("/webhook/cloud")
    def cloud_webhook():
        if channel() != "cloud":
            return jsonify({"error": "channel is not cloud"}), 404
        raw_body = request.get_data(cache=True)
        signature = request.headers.get("X-Hub-Signature-256", "")
        if not cloud.verify_signature(raw_body, signature):
            logger.warning("Webhook da Meta rejeitado: assinatura ausente ou inválida")
            return jsonify({"error": "invalid webhook signature"}), 403

        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            # Assinatura válida mas corpo estranho: 200 para a Meta não
            # reentregar para sempre algo que nunca vamos processar.
            logger.warning("Webhook da Meta com JSON inválido; ignorando")
            return jsonify({"status": "ignored", "reason": "invalid JSON payload"}), 200

        # statuses[] (entregue/lida) já são filtrados no parse: aqui só
        # chegam mensagens de cliente. Pode vir mais de uma por payload.
        for event in cloud.parse_webhook(payload):
            _handle_cloud_message(event)
        # Sempre 200 depois de aceitar, mesmo se um envio falhou: erro
        # aqui faz a Meta reentregar o lote inteiro por dias.
        return jsonify({"status": "success"}), 200

    def _handle_cloud_message(event: dict) -> None:
        number = event["from"]
        message_id = event["message_id"]
        if event["type"] in cloud.IGNORED_TYPES:
            return
        if not claim_message(f"cloud:{message_id}"):
            logger.info("Mensagem %s já processada (reentrega); ignorando", message_id)
            return

        is_text = event["type"] == "text" and bool((event["text"] or "").strip())
        # Histórico ANTES de gravar a atual: a pergunta atual vai separada
        # no prompt e não deve se repetir no histórico.
        history_text = recent_history_text(number) if is_text else ""
        # Gravar a recebida abre/renova a janela de 24h e alimenta a memória.
        record_message(
            number,
            "cliente",
            event["text"].strip() if is_text else f"[{event['type']}]",
            message_id=message_id,
        )

        if is_text:
            reply = build_reply(
                event["text"].strip(),
                history_text=history_text,
                # "Digitando..." na Cloud API = marcar como lida + indicador.
                before_ai=lambda: cloud.mark_read(message_id, typing=True),
            )
            if menu_reply(event["text"].strip()) is not None or not os.getenv(
                "GROQ_API_KEY", ""
            ).strip():
                # Caminho sem IA não chamou o before_ai: marca como lida
                # mesmo assim (tracinhos azuis = "recebemos").
                cloud.mark_read(message_id)
        else:
            cloud.mark_read(message_id)
            reply = get_setting("NON_TEXT_REPLY", DEFAULT_NON_TEXT_REPLY) or DEFAULT_NON_TEXT_REPLY

        sent = cloud.send_text(number, reply)
        if sent:
            record_message(number, "bot", reply, message_id=f"{message_id}:reply")
        finish_message(f"cloud:{message_id}", sent)
        if not sent:
            logger.error(
                "Resposta para %s não foi enviada (ver log da Cloud API); "
                "dedupe liberado para eventual retry.",
                number,
            )

    # ------------------------------------------------------------------
    # Canal WAHA (não oficial, comportamento da parte 2)
    # ------------------------------------------------------------------
    @app.post("/chatbot/webhook/")
    def waha_webhook():
        if channel() != "waha":
            return jsonify({"error": "channel is not waha"}), 404
        raw_body = request.get_data(cache=True)
        signature = request.headers.get("X-Webhook-Hmac", "")
        if not verify_waha_signature(raw_body, signature):
            logger.warning("Webhook rejeitado: assinatura HMAC ausente ou inválida")
            return jsonify({"error": "invalid webhook signature"}), 401

        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "invalid JSON payload"}), 400

        if data.get("event") != "message":
            return jsonify({"status": "ignored", "reason": "unsupported event"}), 200
        payload = data.get("payload")
        if not isinstance(payload, dict) or payload.get("fromMe") is True:
            return jsonify({"status": "ignored", "reason": "not an inbound message"}), 200

        chat_id = payload.get("from")
        message_id = payload.get("id")
        message = payload.get("body")
        if not all(isinstance(value, str) and value.strip() for value in (chat_id, message_id, message)):
            return jsonify({"status": "ignored", "reason": "message has no text or identifiers"}), 200
        if chat_id.endswith("@g.us") or chat_id.endswith("@broadcast"):
            return jsonify({"status": "ignored", "reason": "group and broadcast chats are disabled"}), 200

        session = data.get("session") or get_setting("WAHA_SESSION", "default")
        number = chat_id.split("@")[0]
        if not claim_message(f"waha:{message_id}"):
            return jsonify({"status": "duplicate"}), 200

        history_text = recent_history_text(number)
        record_message(number, "cliente", message.strip(), message_id=f"waha:{message_id}")

        def typing() -> None:
            start_typing(chat_id, session)

        try:
            reply = build_reply(message, history_text=history_text, before_ai=typing)
            waha_send_text(chat_id, reply, session)
        except requests.RequestException:
            finish_message(f"waha:{message_id}", sent=False)
            logger.exception("Falha ao enviar mensagem para WAHA")
            return jsonify({"error": "could not send reply"}), 502
        finally:
            # Encerra o "digitando..." também no fallback/erro de IA.
            # (Se o menu respondeu, start nem foi chamado e stop é inofensivo
            # — mas só chamamos quando a IA estava ligada, como na parte 2.)
            if menu_reply(message) is None and os.getenv("GROQ_API_KEY", "").strip():
                stop_typing(chat_id, session)

        record_message(number, "bot", reply, message_id=f"waha:{message_id}:reply")
        finish_message(f"waha:{message_id}", sent=True)
        logger.info("Resposta enviada para evento %s", message_id)
        return jsonify({"status": "success"}), 200

    return app


app = create_app()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
