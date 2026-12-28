"""Bot de IA: LangChain + Groq, agora com RAG e memória (parte 2).

Na parte 1, o prompt era só: instrução de comportamento + pergunta.
Na parte 2, o prompt final junta quatro peças:

1. Sistema: quem o bot é e as regras (não inventar, ser curto...).
2. Contexto do RAG: trechos dos documentos da empresa parecidos com a
   pergunta (services/rag.py). É a "cola" que a IA consulta — RAG não
   treina o modelo, só aumenta o contexto da pergunta.
3. Histórico: as últimas mensagens da conversa, guardadas no nosso
   SQLite (services/history.py) e entregues prontas para esta função,
   para a IA entender "e no sábado?" depois de falar de entrega. O
   modelo não tem memória própria: a memória é esse texto no prompt.
   (Na parte 2 o histórico era buscado na API do WAHA; na Cloud API não
   existe essa busca, então o histórico virou nosso — nos dois canais.)
4. Pergunta atual do cliente.

Contexto e histórico são opcionais: sem documentos indexados, sem chave
do Hugging Face ou sem histórico, as seções vêm vazias e a IA responde
como na parte 1. Sem GROQ_API_KEY, `ai_reply` devolve None e o app usa
o fallback do menu, igualzinho à parte 1.
"""

from __future__ import annotations

import logging
import os

from services.rag import retrieve_context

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
        "informações acima e os trechos de documentos que vierem no "
        "contexto: se não souber algo (preço, prazo, estoque), diga que "
        "não tem essa informação e sugira escrever *equipe* para falar "
        "com uma pessoa. Nunca invente dados da empresa."
    )


def _human_template() -> str:
    """Molde da mensagem que vai para a IA: contexto + histórico + pergunta."""
    return (
        "Trechos dos documentos da empresa que podem ajudar na resposta:\n"
        "{contexto}\n\n"
        "Últimas mensagens desta conversa:\n"
        "{historico}\n\n"
        "Pergunta atual do cliente:\n"
        "{pergunta}"
    )


def ai_reply(message: str, history_text: str = "") -> str | None:
    """Resposta da IA para um texto livre, ou None se a IA estiver desligada.

    `history_text` é o histórico já formatado (services/history.py);
    vazio = IA responde sem memória (útil nos testes).
    Erros da API da Groq são propagados para quem chamou tratar.
    """
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        return None

    # Contexto (RAG) e histórico nunca quebram a resposta: as duas
    # funções devolvem "" quando algo falta ou falha.
    contexto = retrieve_context(message) or "(nenhum documento consultado)"
    historico = (history_text or "").strip() or "(início da conversa)"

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
            ("human", _human_template()),
        ]
    )
    # A chain: prompt -> modelo -> texto puro.
    chain = prompt | model | StrOutputParser()
    answer = chain.invoke(
        {"contexto": contexto, "historico": historico, "pergunta": message}
    )
    answer = (answer or "").strip()
    if not answer:
        logger.warning("IA devolveu resposta vazia; usando fallback")
        return None
    return answer
