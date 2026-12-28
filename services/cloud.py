"""Cliente da WhatsApp Cloud API (a API OFICIAL da Meta) + parse do webhook.

É a "tomada" nova do projeto: o cérebro (menu, RAG, IA, histórico) é o
mesmo da parte 2; o que muda é como a mensagem entra e sai.

- Entrada: a Meta chama nosso webhook (GET de verificação + POST com as
  mensagens). `parse_webhook` transforma o payload dela numa lista
  simples de mensagens; `verify_signature` confere a assinatura.
- Saída: chamamos a Graph API em
  POST https://graph.facebook.com/{GRAPH_API_VERSION}/{META_PHONE_NUMBER_ID}/messages
  com o token no cabeçalho Authorization: Bearer ...

Regras da Meta que este módulo respeita:

1. Janela de 24h: texto livre só dentro de 24h da última mensagem do
   cliente. Fora da janela, `send_text` NÃO envia (devolve False e
   registra aviso), a menos que um template de reabertura esteja
   configurado no .env (REOPEN_TEMPLATE_NAME) — aí envia o template,
   que é o caminho oficial para reabrir conversa. Resposta a webhook é
   sempre dentro da janela (o cliente acabou de escrever), então o
   fluxo normal do bot não é afetado.
2. Template: mensagem pré-aprovada pela Meta, único jeito de iniciar
   conversa fora da janela. `send_template` monta o payload oficial.
3. "Digitando...": existe na Cloud API, mas acoplado à confirmação de
   leitura — um POST com status=read + typing_indicator marca a
   mensagem como lida (tracinhos azuis) E mostra "digitando..." por até
   25 segundos ou até respondermos. Não há typing sem leitura, nem
   "parar de digitar" separado (responder encerra). É best-effort:
   se falhar, o bot responde do mesmo jeito.

Nenhuma função de envio levanta exceção para quem chama: erro de rede
ou da Graph API vira log + retorno False. O webhook precisa responder
200 rápido para a Meta não ficar reentregando o evento (ela reentrega
por dias; o dedupe por wamid protege contra resposta duplicada, mas
não queremos depender disso à toa).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os

import requests

from services.history import is_window_open

logger = logging.getLogger("wpp_bot")

# Versão da Graph API vigente em dez/2026 (v27.0, lançada em 04/11/2026).
# Fica no .env (GRAPH_API_VERSION) porque a Meta lança versão nova a cada
# poucos meses e aposenta as antigas em ~2 anos: trocar é editar uma linha.
DEFAULT_GRAPH_API_VERSION = "v27.0"

# Tipos de mensagem que não são texto e não geram resposta automática:
# reação (emoji numa mensagem) e avisos de sistema. Responder "só
# entendo texto" para um 👍 seria ruído. Áudio/imagem/etc. recebem a
# resposta educada configurável (ver app.py).
IGNORED_TYPES = {"reaction", "system"}


def _setting(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _messages_url() -> str:
    version = _setting("GRAPH_API_VERSION", DEFAULT_GRAPH_API_VERSION) or DEFAULT_GRAPH_API_VERSION
    phone_number_id = _setting("META_PHONE_NUMBER_ID")
    return f"https://graph.facebook.com/{version}/{phone_number_id}/messages"


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {_setting('META_ACCESS_TOKEN')}",
        "Content-Type": "application/json",
    }


def _post(payload: dict) -> bool:
    """POST na Graph API. True se a Meta aceitou; False (com log) se não."""
    if not _setting("META_ACCESS_TOKEN") or not _setting("META_PHONE_NUMBER_ID"):
        logger.error(
            "Cloud API sem configuração: preencha META_ACCESS_TOKEN e "
            "META_PHONE_NUMBER_ID no .env; mensagem não enviada."
        )
        return False
    try:
        response = requests.post(
            _messages_url(), json=payload, headers=_headers(), timeout=(3.05, 15)
        )
        response.raise_for_status()
    except requests.RequestException as error:
        # Inclui o corpo do erro da Meta quando existe: é nele que vem o
        # código que explica (token expirado, janela fechada, template
        # inexistente...). Sem isso, depurar é chute.
        detail = ""
        if getattr(error, "response", None) is not None:
            detail = f" | resposta da Meta: {error.response.text[:500]}"
        logger.error("Falha ao chamar a Cloud API: %s%s", error, detail)
        return False
    return True


# --------------------------------------------------------------------------
# Assinatura do webhook (X-Hub-Signature-256)
# --------------------------------------------------------------------------
def verify_signature(raw_body: bytes, signature_header: str) -> bool:
    """Confere se o POST veio mesmo da Meta.

    A Meta assina o corpo CRU da requisição com HMAC SHA-256 usando o
    App Secret do nosso app, e manda o resultado no cabeçalho
    X-Hub-Signature-256 no formato "sha256=<hex>". Recalculamos e
    comparamos em tempo constante (compare_digest).

    Sem META_APP_SECRET configurado, rejeitamos tudo (fail-closed):
    aceitar webhook sem assinatura deixaria qualquer um na internet
    fingir ser um cliente e fazer o bot responder (e gastar IA/cota).
    Para teste local, o App Secret existe desde a criação do app na
    Meta — copie ele para o .env mesmo no teste, não há motivo para
    rodar sem.
    """
    secret = _setting("META_APP_SECRET")
    if not secret:
        logger.error(
            "META_APP_SECRET vazio no .env: webhook rejeitado. Copie o "
            "App Secret do app (Meta for Developers > Configurações > Básico)."
        )
        return False
    if not signature_header:
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    received = signature_header.strip().lower()
    if received.startswith("sha256="):
        received = received[len("sha256="):]
    return hmac.compare_digest(expected, received)


# --------------------------------------------------------------------------
# Parse do payload do webhook
# --------------------------------------------------------------------------
def parse_webhook(payload: dict) -> list[dict]:
    """Extrai as mensagens recebidas do payload da Meta.

    O formato oficial é aninhado: entry[] -> changes[] -> value, e dentro
    de value pode vir `messages[]` (mensagem do cliente) ou `statuses[]`
    (entregue/lida/falhou das mensagens que NÓS enviamos). Statuses são
    ignorados aqui de propósito: servem para relatório, não para
    responder. Um payload pode trazer várias mensagens — tratamos todas.

    Devolve lista de dicts: {message_id, from, type, text, timestamp}.
    `text` só vem preenchido para mensagem de texto (e para resposta de
    botão/lista interativa, cujo título tratamos como texto digitado —
    assim "1" continua funcionando se um dia houver botões).
    """
    events: list[dict] = []
    if not isinstance(payload, dict):
        return events
    for entry in payload.get("entry") or []:
        if not isinstance(entry, dict):
            continue
        for change in entry.get("changes") or []:
            if not isinstance(change, dict):
                continue
            value = change.get("value")
            if not isinstance(value, dict):
                continue
            # value.get("statuses") é ignorado: confirmação de entrega/
            # leitura das nossas mensagens, nada para responder.
            for message in value.get("messages") or []:
                if not isinstance(message, dict):
                    continue
                sender = message.get("from")
                message_id = message.get("id")
                msg_type = message.get("type") or ""
                if not sender or not message_id:
                    # Sem remetente não há para quem responder. (A Meta
                    # está migrando para IDs de usuário/username em que o
                    # número pode não vir; tratar isso é etapa futura —
                    # ver limitações no README.)
                    logger.warning("Mensagem da Meta sem from/id; ignorando: %s", message)
                    continue
                text = None
                if msg_type == "text":
                    text = (message.get("text") or {}).get("body")
                elif msg_type == "interactive":
                    interactive = message.get("interactive") or {}
                    reply = interactive.get("button_reply") or interactive.get("list_reply") or {}
                    text = reply.get("title")
                    if text:
                        msg_type = "text"
                events.append(
                    {
                        "message_id": message_id,
                        "from": sender,
                        "type": msg_type,
                        "text": text,
                        "timestamp": message.get("timestamp"),
                    }
                )
    return events


# --------------------------------------------------------------------------
# Envio: texto livre, template, leitura + "digitando..."
# --------------------------------------------------------------------------
def send_template(to: str, name: str, language: str = "pt_BR", params: list | None = None) -> bool:
    """Envia um template aprovado pela Meta (único caminho fora da janela).

    `params` preenche as variáveis {{1}}, {{2}}... do corpo do template,
    na ordem. Template sem variável: passe params vazio/None.
    """
    template: dict = {"name": name, "language": {"code": language}}
    if params:
        template["components"] = [
            {
                "type": "body",
                "parameters": [{"type": "text", "text": str(param)} for param in params],
            }
        ]
    return _post(
        {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "template",
            "template": template,
        }
    )


def send_text(to: str, text: str) -> bool:
    """Envia texto livre, respeitando a janela de 24h.

    Dentro da janela: envia normal. Fora da janela: NÃO envia texto
    livre (a Meta recusaria e ainda marcaria o número); se houver
    template de reabertura configurado (REOPEN_TEMPLATE_NAME), envia o
    template no lugar e devolve o resultado dele; sem template, devolve
    False com aviso no log. Template de reabertura só deve ser usado
    com opt-in do cliente (ver README).
    """
    if not is_window_open(to):
        reopen_name = _setting("REOPEN_TEMPLATE_NAME")
        if reopen_name:
            logger.info(
                "Janela de 24h fechada para %s; enviando template de "
                "reabertura %s no lugar do texto livre.",
                to,
                reopen_name,
            )
            params = [p for p in _setting("REOPEN_TEMPLATE_PARAMS").split("|") if p]
            return send_template(
                to,
                reopen_name,
                language=_setting("REOPEN_TEMPLATE_LANGUAGE", "pt_BR") or "pt_BR",
                params=params,
            )
        logger.warning(
            "Janela de 24h fechada para %s e nenhum REOPEN_TEMPLATE_NAME "
            "configurado: texto livre NÃO enviado.",
            to,
        )
        return False
    return _post(
        {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "text",
            "text": {"body": text},
        }
    )


def mark_read(message_id: str, typing: bool = False) -> bool:
    """Marca a mensagem como lida; com typing=True, mostra "digitando...".

    Na Cloud API as duas coisas são o mesmo POST: status=read +
    typing_indicator. O indicador some quando respondemos ou após
    25 segundos. Best-effort: falha aqui nunca pode quebrar a resposta,
    por isso devolve bool em vez de levantar exceção.
    """
    payload: dict = {
        "messaging_product": "whatsapp",
        "status": "read",
        "message_id": message_id,
    }
    if typing:
        payload["typing_indicator"] = {"type": "text"}
    try:
        return _post(payload)
    except Exception:  # _post já trata rede; isto é cinto e suspensório
        logger.warning("Não consegui marcar como lida a mensagem %s", message_id)
        return False
