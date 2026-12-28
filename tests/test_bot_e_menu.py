"""Testes unitários do menu e do bot de IA (sem rede)."""

from services.bot import ai_reply
from services.menu import menu_reply


def test_menu_texto_livre_retorna_none():
    # None = "não é opção do menu": quem responde é a IA ou o fallback.
    assert menu_reply("vocês entregam no sábado?") is None


def test_menu_ignora_caixa_e_espacos():
    assert menu_reply("  OI  ") is not None
    assert menu_reply("Equipe") is not None


def test_ia_desligada_sem_chave(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert ai_reply("qualquer pergunta") is None


def test_ia_com_chave_monta_a_chain(monkeypatch):
    # Troca o ChatGroq por um modelo falso: prova que prompt -> modelo ->
    # parser está ligado certo, sem chamar a Groq de verdade.
    from langchain_core.messages import AIMessage
    from langchain_core.runnables import RunnableLambda

    monkeypatch.setenv("GROQ_API_KEY", "chave-falsa-de-teste")
    fake_model = RunnableLambda(lambda prompt: AIMessage(content="Resposta da IA falsa."))
    monkeypatch.setattr("langchain_groq.ChatGroq", lambda **kwargs: fake_model)
    assert ai_reply("vocês entregam no sábado?") == "Resposta da IA falsa."
