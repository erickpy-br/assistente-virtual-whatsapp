"""Histórico próprio da conversa + janela de 24h, em SQLite (versão oficial).

Por que este módulo existe: na Cloud API da Meta NÃO existe um endpoint
para "buscar as últimas mensagens da conversa" como existia no WAHA.
Se o bot quer memória (para entender "e no sábado?" depois de falar de
entrega), quem guarda as mensagens somos nós. Então gravamos, num banco
SQLite nosso:

- cada mensagem do cliente e cada resposta do bot (papel, texto, hora);
- a hora da última mensagem recebida de cada número — é ela que diz se
  a janela de 24h da Meta está aberta (dentro dela pode texto livre;
  fora, só template aprovado).

Decisão desta versão: o histórico é o MESMO nos dois canais (cloud e
waha). Uma regra só, mais simples de ensinar e de testar, e o bot não
depende da API do WAHA para lembrar da conversa. O preço dessa escolha:
mensagem que um atendente humano mandar manualmente pelo celular/app
não entra neste histórico (no WAHA ela entrava, porque buscávamos lá).
O `fetch_history` continua em services/waha.py, sem uso pelo bot.

LGPD: conversa de cliente é dado pessoal. Este banco fica no servidor
da empresa, guarda só o necessário para o atendimento (número, texto,
hora) e não deve ser compartilhado nem usado para outra finalidade.
Defina um prazo de retenção e apague o que passar dele (ver README).

O banco fica em DATA_DIR/history.sqlite3 (a pasta data/, que no Docker
é volume persistente). Nos testes, DATA_DIR aponta para pasta temporária.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import time
from pathlib import Path

logger = logging.getLogger("wpp_bot")

# Janela de atendimento da Meta: 24 horas desde a última msg do cliente.
WINDOW_SECONDS = 24 * 60 * 60


def _db_path() -> Path:
    data_dir = Path(os.getenv("DATA_DIR", str(Path(__file__).parent.parent / "data")))
    return data_dir / "history.sqlite3"


def _connect() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.execute(
        "CREATE TABLE IF NOT EXISTS messages ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "number TEXT NOT NULL, "
        "role TEXT NOT NULL, "  # 'cliente' ou 'bot'
        "text TEXT NOT NULL, "
        "message_id TEXT UNIQUE, "  # wamid/id do canal: evita duplicar em retry
        "created_at REAL NOT NULL)"
    )
    connection.execute(
        "CREATE TABLE IF NOT EXISTS contacts ("
        "number TEXT PRIMARY KEY, "
        "last_inbound_at REAL NOT NULL)"
    )
    return connection


def record_message(
    number: str,
    role: str,
    text: str,
    message_id: str | None = None,
    created_at: float | None = None,
) -> None:
    """Grava uma mensagem (do cliente ou do bot) no histórico.

    Se `message_id` já existir, não duplica: é o que protege o histórico
    quando o webhook é reentregue ou quando liberamos o dedupe para
    retry depois de uma falha de envio.
    Mensagem do cliente também atualiza a "última recebida" do número,
    que é o relógio da janela de 24h.
    """
    now = time.time() if created_at is None else created_at
    db = _connect()
    try:
        db.execute(
            "INSERT OR IGNORE INTO messages (number, role, text, message_id, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (number, role, text, message_id, now),
        )
        if role == "cliente":
            db.execute(
                "INSERT INTO contacts (number, last_inbound_at) VALUES (?, ?)"
                " ON CONFLICT(number) DO UPDATE SET"
                " last_inbound_at = MAX(last_inbound_at, excluded.last_inbound_at)",
                (number, now),
            )
        db.commit()
    finally:
        db.close()


def recent_history_text(number: str, limit: int | None = None) -> str:
    """Últimas mensagens da conversa, formatadas para colar no prompt.

    Mesmo formato da parte 2 (o que o prompt já conhecia):

        Cliente: vocês entregam no sábado?
        Atendente: Entregamos sim, até às 14h.

    A quantidade vem de HISTORY_LIMIT no .env (padrão: 10). Quem chama
    busca o histórico ANTES de gravar a mensagem atual, então a pergunta
    atual não se repete aqui (ela vai separada no prompt).
    Qualquer falha devolve "" e a IA responde sem memória.
    """
    if limit is None:
        try:
            limit = int(os.getenv("HISTORY_LIMIT", "").strip() or 10)
        except ValueError:
            limit = 10
    try:
        db = _connect()
        try:
            rows = db.execute(
                "SELECT role, text FROM messages WHERE number = ?"
                " ORDER BY created_at DESC, id DESC LIMIT ?",
                (number, limit),
            ).fetchall()
        finally:
            db.close()
    except sqlite3.Error:
        logger.exception("Não consegui ler o histórico de %s", number)
        return ""
    lines = []
    for role, text in reversed(rows):  # volta para ordem cronológica
        author = "Atendente" if role == "bot" else "Cliente"
        lines.append(f"{author}: {text.strip()}")
    return "\n".join(lines)


def last_inbound_at(number: str) -> float | None:
    """Hora (epoch) da última mensagem recebida desse número, ou None."""
    try:
        db = _connect()
        try:
            row = db.execute(
                "SELECT last_inbound_at FROM contacts WHERE number = ?", (number,)
            ).fetchone()
        finally:
            db.close()
    except sqlite3.Error:
        logger.exception("Não consegui ler a janela de 24h de %s", number)
        return None
    return row[0] if row else None


def is_window_open(number: str, now: float | None = None) -> bool:
    """True se o cliente escreveu há menos de 24h (pode texto livre).

    Número que nunca escreveu (ou escreveu há mais de 24h) = janela
    fechada: para falar com ele, só template aprovado pela Meta.
    """
    last = last_inbound_at(number)
    if last is None:
        return False
    current = time.time() if now is None else now
    return (current - last) < WINDOW_SECONDS
