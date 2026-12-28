"""Bot de IA da parte 1: LangChain + Groq (modelo Llama).

Como funciona, em três peças (a "chain" do LangChain):

1. Prompt: o texto de instrução (quem o bot é) + a pergunta do cliente.
2. Modelo: o ChatGroq, que manda o prompt para a API da Groq.
3. Parser: transforma a resposta do modelo em texto puro.

Nesta parte o bot NÃO tem memória: cada mensagem é respondida sozinha,
sem lembrar das anteriores. Memória e RAG (responder usando documentos)
são a parte 2 do projeto.

Se a chave GROQ_API_KEY não estiver configurada, `ai_reply` devolve None
e o app usa a resposta de fallback do menu. Se a IA der erro (rede, limite
da conta etc.), a exceção sobe para o app.py, que também cai no fallback —
o webhook nunca quebra por causa da IA.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger("wpp_bot")

# Modelo padrão na Groq. Dá para trocar no .env com GROQ_MODEL, sem mexer
# no código (modelos são aposentados de tempos em tempos).
DEFAULT_MODEL = "llama-3.3-70b-versatile"


def _system_prompt() -> str:
    """Instrução de comportamento do bot, montada a partir do .env."""
    custom = os.getenv("AI_SYSTEM_PROMPT", "").strip()
    if custom:
        return custom
    company = os.getenv("COMPANY_NAME", "Nossa empresa").strip()
    description = os.getenv("COMPANY_DESCRIPTION", "").strip()
    hours = os.getenv("COMPANY_HOURS", "").strip()
    services = os.getenv("COMPANY_SERVICES", "").strip()
    return (
        f"Você é o assistente virtual de atendimento da empresa {company}, "
        "respondendo clientes pelo WhatsApp em português do Brasil.\n"
        f"Sobre a empresa: {description}\n"
        f"Horário de atendimento: {hours}\n"
        f"Produtos e serviços: {services}\n"
        "Responda de forma curta, educada e direta. Use apenas as "
        "informações acima: se não souber algo (preço, prazo, estoque), "
        "diga que não tem essa informação e sugira escrever *equipe* para "
        "falar com uma pessoa. Nunca invente dados da empresa."
    )


def ai_reply(message: str) -> str | None:
    """Resposta da IA para um texto livre, ou None se a IA estiver desligada.

    A IA é considerada desligada quando GROQ_API_KEY está vazia.
    Erros da API da Groq são propagados para quem chamou tratar.
    """
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        return None

    # Imports aqui dentro: sem chave, o app nem precisa carregar o
    # LangChain, e os testes conseguem rodar sem a IA de verdade.
    from langchain_core.output_parsers import StrOutputParser
    from langchain_core.prompts import ChatPromptTemplate
    from langchain_groq import ChatGroq

    model = ChatGroq(
        model=os.getenv("GROQ_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL,
        api_key=api_key,
        temperature=0.3,  # baixo = respostas mais previsíveis e fiéis
        timeout=30,
        max_retries=1,
    )
    prompt = ChatPromptTemplate.from_messages(
        [
            ("system", _system_prompt()),
            ("human", "{pergunta}"),
        ]
    )
    # A chain: prompt -> modelo -> texto puro.
    chain = prompt | model | StrOutputParser()
    answer = chain.invoke({"pergunta": message})
    answer = (answer or "").strip()
    if not answer:
        logger.warning("IA devolveu resposta vazia; usando fallback")
        return None
    return answer
