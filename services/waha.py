"""Cliente simples da API do WAHA.

O WAHA roda em outro container (porta 3000) e expõe uma API HTTP.
Aqui fica só o que o bot precisa: enviar uma mensagem de texto.
"""

from __future__ import annotations

import os

import requests


def send_text(chat_id: str, text: str, session: str) -> None:
    """Envia `text` para a conversa `chat_id` usando a sessão do WAHA.

    Levanta `requests.RequestException` se o WAHA não responder ou
    devolver erro — quem chama (app.py) decide o que fazer com a falha.
    """
    base_url = os.getenv("WAHA_BASE_URL", "http://waha:3000").strip().rstrip("/")
    api_key = os.getenv("WAHA_API_KEY", "").strip()
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["X-Api-Key"] = api_key
    response = requests.post(
        f"{base_url}/api/sendText",
        json={"session": session, "chatId": chat_id, "text": text},
        headers=headers,
        timeout=(3.05, 15),
    )
    response.raise_for_status()
