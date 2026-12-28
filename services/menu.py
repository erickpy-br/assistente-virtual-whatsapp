"""Menu de atendimento por palavras-chave.

Este módulo guarda as respostas fixas do atendimento (oi / 1 / 2 / 3 / equipe).
A função `menu_reply` devolve a resposta do menu quando a mensagem combina com
alguma opção conhecida, ou `None` quando é um texto livre — nesse caso quem
responde é a IA (services/bot.py) ou, sem IA, a mensagem de fallback abaixo.
"""

from __future__ import annotations

import os
import re


def get_setting(name: str, default: str = "") -> str:
    """Lê uma variável de ambiente e tira espaços das pontas."""
    return os.getenv(name, default).strip()


# Resposta usada quando o texto livre não vai para a IA (sem chave da Groq
# ou quando a IA falha). É a mesma resposta que o projeto já tinha.
FALLBACK_REPLY = (
    "Não encontrei essa informação. Envie *oi* para ver as opções ou "
    "escreva *equipe* para pedir atendimento humano."
)


def menu_reply(message: str) -> str | None:
    """Resposta do menu para `message`, ou None se for texto livre."""
    # Normaliza: minúsculas e espaços simples, para " OI " e "oi" serem iguais.
    normalized = " ".join(message.casefold().split())
    company = get_setting("COMPANY_NAME", "Nossa empresa")
    description = get_setting("COMPANY_DESCRIPTION", "Estamos prontos para ajudar.")
    hours = get_setting("COMPANY_HOURS", "Consulte nossos horários com a equipe.")
    services = get_setting("COMPANY_SERVICES", "Fale conosco para conhecer nossos serviços.")

    if re.search(r"\b(oi|olá|ola|bom dia|boa tarde|boa noite)\b", normalized):
        return (
            f"Olá! Você está falando com {company}. Como podemos ajudar?\n\n"
            "1 - Sobre a empresa\n"
            "2 - Horários\n"
            "3 - Produtos e serviços\n"
            "4 - Falar com a equipe"
        )
    if normalized in {"1", "empresa", "sobre", "sobre a empresa", "informações", "informacoes"}:
        return f"{company}: {description}"
    if normalized in {"2", "horário", "horario", "horários", "horarios", "funcionamento"}:
        return f"Nosso horário de atendimento: {hours}"
    if normalized in {"3", "serviços", "servicos", "produtos", "preços", "precos", "valores"}:
        return f"Produtos e serviços: {services}"
    if normalized in {"4", "atendente", "humano", "equipe", "pessoa"}:
        return (
            "Vou encaminhar sua mensagem para a equipe. Assim que possível, "
            "alguém continuará o atendimento por aqui."
        )
    return None
