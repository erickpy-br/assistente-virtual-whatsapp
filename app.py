"""Aplicação Flask que recebe o webhook do WAHA e responde no WhatsApp.

Fluxo de uma mensagem:
1. O WAHA recebe a mensagem no WhatsApp e chama POST /chatbot/webhook/.
2. Conferimos a assinatura HMAC (prova de que quem chamou foi o WAHA).
3. Ignoramos o que não é mensagem de cliente: outros eventos, mensagens
   enviadas por nós (fromMe), grupos e broadcast — isso evita loop.
4. Deduplicamos pelo ID da mensagem no SQLite: se o WAHA reenviar o mesmo
   evento, não respondemos duas vezes.
5. Escolhemos a resposta: menu por palavras-chave (oi/1/2/3/equipe);
   texto livre vai para a IA (services/bot.py) quando há GROQ_API_KEY —
   na parte 2, com contexto dos documentos (RAG) e histórico da conversa,
   e mostrando "digitando..." enquanto a IA pensa. Menu responde direto,
   sem IA e sem "digitando...". Sem IA ou com erro dela, usamos a
   resposta de fallback do menu.
6. Enviamos a resposta de volta pela API do WAHA (services/waha.py).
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

from services.bot import ai_reply
from services.menu import FALLBACK_REPLY, get_setting, menu_reply
from services.waha import send_text, start_typing, stop_typing

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper())
logger = logging.getLogger("wpp_bot")

DATA_DIR = Path(os.getenv("DATA_DIR", str(Path(__file__).parent / "data")))
DATABASE_PATH = DATA_DIR / "processed_messages.sqlite3"


def get_db() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE_PATH, timeout=10)
    connection.execute(
        "CREATE TABLE IF NOT EXISTS processed_messages ("
        "message_id TEXT PRIMARY KEY, status TEXT NOT NULL DEFAULT 'processing')"
    )
    return connection


def verify_webhook_signature(raw_body: bytes, signature: str) -> bool:
    secret = get_setting("WEBHOOK_HMAC_SECRET")
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected, signature.strip().lower())


def build_reply(message: str, chat_id: str | None = None, session: str | None = None) -> str:
    """Resposta final para uma mensagem: menu, IA ou fallback.

    Menu responde direto, sem IA. Texto livre vai para a IA (com RAG e
    histórico, parte 2) mostrando "digitando..." enquanto ela pensa —
    mas só quando a IA está ligada; sem GROQ_API_KEY, cai no fallback
    sem fingir que está digitando.
    """
    reply = menu_reply(message)
    if reply is not None:
        return reply
    if not os.getenv("GROQ_API_KEY", "").strip():
        return FALLBACK_REPLY
    typing = bool(chat_id and session)
    if typing:
        start_typing(chat_id, session)
    try:
        reply = ai_reply(message, chat_id=chat_id, session=session)
    except Exception:
        # IA fora do ar, chave inválida, limite estourado... nada disso pode
        # derrubar o webhook: o cliente recebe o fallback e o erro fica no log.
        logger.exception("Falha ao gerar resposta com a IA; usando fallback")
        reply = None
    finally:
        if typing:
            stop_typing(chat_id, session)
    return reply or FALLBACK_REPLY


def create_app() -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024

    @app.get("/health")
    def health():
        return jsonify({"status": "ok"}), 200

    @app.post("/chatbot/webhook/")
    def webhook():
        raw_body = request.get_data(cache=True)
        signature = request.headers.get("X-Webhook-Hmac", "")
        if not verify_webhook_signature(raw_body, signature):
            logger.warning("Webhook rejeitado: assinatura HMAC ausente ou inválida")
            return jsonify({"error": "invalid webhook signature"}), 401

        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "invalid JSON payload"}), 400

        # The WAHA `message` event contains messages received in the chat. Still
        # validate fromMe, so a manually configured broader event cannot loop.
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
        db = get_db()
        try:
            cursor = db.execute(
                "INSERT OR IGNORE INTO processed_messages (message_id) VALUES (?)",
                (message_id,),
            )
            db.commit()
            if cursor.rowcount == 0:
                return jsonify({"status": "duplicate"}), 200

            reply = build_reply(message, chat_id=chat_id, session=session)
            send_text(chat_id, reply, session)
            db.execute("UPDATE processed_messages SET status = 'sent' WHERE message_id = ?", (message_id,))
            db.commit()
            logger.info("Resposta enviada para evento %s", message_id)
            return jsonify({"status": "success"}), 200
        except requests.RequestException:
            db.execute("DELETE FROM processed_messages WHERE message_id = ?", (message_id,))
            db.commit()
            logger.exception("Falha ao enviar mensagem para WAHA")
            return jsonify({"error": "could not send reply"}), 502
        finally:
            db.close()

    return app


app = create_app()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
