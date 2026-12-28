"""Cliente simples da API do WAHA.

O WAHA roda em outro container (porta 3000) e expõe uma API HTTP.
Na parte 1, aqui só tinha o envio de mensagem. A parte 2 adiciona:

- `start_typing` / `stop_typing`: mostra "digitando..." no WhatsApp do
  cliente enquanto a IA pensa (a resposta da IA leva alguns segundos e,
  sem isso, parece que o bot morreu).
- `fetch_history`: busca as últimas mensagens da conversa para a IA ter
  memória do que já foi falado (o modelo em si não lembra de nada entre
  uma chamada e outra — quem monta a memória somos nós, no prompt).

Typing e histórico são enfeite/reforço: se falharem, o bot responde do
mesmo jeito. Por isso essas funções nunca levantam exceção.
"""

from __future__ import annotations

import logging
import os

import requests

logger = logging.getLogger("wpp_bot")


def _base_url() -> str:
    return os.getenv("WAHA_BASE_URL", "http://waha:3000").strip().rstrip("/")


def _headers() -> dict:
    headers = {"Content-Type": "application/json"}
    api_key = os.getenv("WAHA_API_KEY", "").strip()
    if api_key:
        headers["X-Api-Key"] = api_key
    return headers


def send_text(chat_id: str, text: str, session: str) -> None:
    """Envia `text` para a conversa `chat_id` usando a sessão do WAHA.

    Levanta `requests.RequestException` se o WAHA não responder ou
    devolver erro — quem chama (app.py) decide o que fazer com a falha.
    """
    response = requests.post(
        f"{_base_url()}/api/sendText",
        json={"session": session, "chatId": chat_id, "text": text},
        headers=_headers(),
        timeout=(3.05, 15),
    )
    response.raise_for_status()


def _typing(endpoint: str, chat_id: str, session: str) -> None:
    try:
        response = requests.post(
            f"{_base_url()}/api/{endpoint}",
            json={"session": session, "chatId": chat_id},
            headers=_headers(),
            timeout=(3.05, 5),
        )
        response.raise_for_status()
    except requests.RequestException:
        # "Digitando..." é cosmético: se o WAHA recusar, segue o jogo.
        logger.warning("WAHA não aceitou %s para %s", endpoint, chat_id)


def start_typing(chat_id: str, session: str) -> None:
    """Mostra "digitando..." na conversa do cliente."""
    _typing("startTyping", chat_id, session)


def stop_typing(chat_id: str, session: str) -> None:
    """Esconde o "digitando..." (o envio da resposta já faz isso, mas
    chamamos mesmo assim para o caso de a IA cair no fallback)."""
    _typing("stopTyping", chat_id, session)


def fetch_history(chat_id: str, session: str, current_message: str = "") -> str:
    """Últimas mensagens da conversa, formatadas para colar no prompt.

    Devolve algo como:

        Cliente: vocês entregam no sábado?
        Atendente: Entregamos sim, até às 14h.

    A quantidade vem de HISTORY_LIMIT no .env (padrão: 10). A mensagem
    atual é retirada do histórico, porque ela já vai separada no prompt
    como a pergunta — repetir confundiria o modelo. Qualquer falha
    devolve "" e a IA responde sem memória, como na parte 1.
    """
    try:
        limit = int(os.getenv("HISTORY_LIMIT", "").strip() or 10)
    except ValueError:
        limit = 10
    try:
        response = requests.get(
            f"{_base_url()}/api/{session}/chats/{chat_id}/messages",
            params={"limit": limit + 1, "downloadMedia": "false"},
            headers=_headers(),
            timeout=(3.05, 10),
        )
        response.raise_for_status()
        messages = response.json()
    except (requests.RequestException, ValueError):
        logger.warning("Não consegui buscar o histórico de %s", chat_id)
        return ""
    if not isinstance(messages, list):
        return ""

    # A API devolve da mais nova para a mais antiga; o prompt lê melhor
    # em ordem cronológica, então ordenamos pelo timestamp quando ele vem.
    messages = [m for m in messages if isinstance(m, dict) and (m.get("body") or "").strip()]
    messages.sort(key=lambda m: m.get("timestamp") or 0)

    # Tira a mensagem atual do fim da lista (ela já é a pergunta do prompt).
    if messages and current_message and not messages[-1].get("fromMe"):
        if messages[-1]["body"].strip() == current_message.strip():
            messages = messages[:-1]

    lines = []
    for message in messages[-limit:]:
        author = "Atendente" if message.get("fromMe") else "Cliente"
        lines.append(f"{author}: {message['body'].strip()}")
    return "\n".join(lines)
