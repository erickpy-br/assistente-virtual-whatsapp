"""Testes herdados da parte 2: RAG, histórico WAHA e "digitando..." (sem rede).

O bot agora usa o histórico próprio (services/history.py, testado em
test_cloud.py); o fetch_history do WAHA segue no código e testado aqui.

Os embeddings de verdade vêm da API do Hugging Face; aqui usamos um
embedding fake determinístico (contagem de palavras) que imita a ideia
central: textos com palavras parecidas geram vetores parecidos. Assim o
Chroma de verdade é exercitado — ingestão, persistência e busca — sem
precisar de chave nem internet.
"""

import hashlib
import math
import re
from unittest.mock import MagicMock

import pytest
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings

from conftest import post_webhook, sent_text
from services import bot as bot_module
from services import rag
from services.waha import fetch_history, start_typing, stop_typing


class HashEmbeddings(Embeddings):
    """Embedding fake: cada palavra soma 1 numa posição fixa do vetor."""

    DIM = 256

    def _embed(self, text: str) -> list[float]:
        vector = [0.0] * self.DIM
        for word in re.findall(r"\w+", text.casefold()):
            index = int(hashlib.md5(word.encode()).hexdigest(), 16) % self.DIM
            vector[index] += 1.0
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]

    def embed_documents(self, texts):
        return [self._embed(t) for t in texts]

    def embed_query(self, text):
        return self._embed(text)


FAQ = (
    "Entregas: fazemos entregas de segunda a sábado, no sábado até às 14h.\n"
    "Trocas: você pode trocar em até 30 dias corridos após o recebimento.\n"
    "Pagamento: aceitamos Pix com 5% de desconto e cartão em até 3 vezes."
)


@pytest.fixture()
def indexed(tmp_path):
    """Pasta data/ com o FAQ de exemplo já indexado no Chroma."""
    data = tmp_path / "data"
    data.mkdir()
    (data / "faq.txt").write_text(FAQ, encoding="utf-8")
    persist = tmp_path / "chroma"
    total = rag.ingest(folder=data, persist=persist, embeddings=HashEmbeddings())
    return data, persist, total


# ------------------------------------------------------------------ chunks
def test_chunking_respeita_tamanho_e_overlap(monkeypatch):
    monkeypatch.setenv("CHUNK_SIZE", "200")
    monkeypatch.setenv("CHUNK_OVERLAP", "50")
    texto = " ".join(f"frase numero {i} sobre entregas e trocas." for i in range(40))
    chunks = rag.split_documents([Document(page_content=texto)])
    assert len(chunks) > 1
    assert all(len(c.page_content) <= 200 for c in chunks)
    # Overlap: o começo do segundo pedaço repete o fim do primeiro.
    assert chunks[1].page_content[:30] in chunks[0].page_content


# ----------------------------------------------------------------- loaders
def test_loaders_txt_e_csv(tmp_path):
    (tmp_path / "notas.txt").write_text("Horário especial de feriado: até 12h.", encoding="utf-8")
    (tmp_path / "precos.csv").write_text("produto,preco\ncamiseta,49.90\n", encoding="utf-8")
    (tmp_path / "ignorar.md").write_text("não entra", encoding="utf-8")
    docs = rag.load_documents(tmp_path)
    sources = {d.metadata["source"] for d in docs}
    assert sources == {"notas.txt", "precos.csv"}
    assert any("camiseta" in d.page_content for d in docs)


def test_loaders_pasta_inexistente_devolve_vazio(tmp_path):
    assert rag.load_documents(tmp_path / "nao-existe") == []


# ------------------------------------------------------- ingestão + busca
def test_ingestao_e_retriever_acham_o_trecho_certo(indexed):
    _data, persist, total = indexed
    assert total >= 1
    contexto = rag.retrieve_context(
        "vocês fazem entrega no sábado?", embeddings=HashEmbeddings(), persist=persist
    )
    assert "sábado" in contexto
    assert "faq.txt" in contexto  # a fonte vai junto do trecho


def test_ingestao_recria_e_apaga_documento_velho(indexed):
    data, persist, _total = indexed
    (data / "faq.txt").write_text("Agora só falamos de garantia de 12 meses.", encoding="utf-8")
    rag.ingest(folder=data, persist=persist, embeddings=HashEmbeddings())
    contexto = rag.retrieve_context(
        "entrega sábado", embeddings=HashEmbeddings(), persist=persist
    )
    assert "sábado" not in contexto  # trecho velho não responde mais


def test_ingestao_sem_documentos_da_erro_claro(tmp_path):
    with pytest.raises(ValueError, match="Nenhum documento"):
        rag.ingest(folder=tmp_path, persist=tmp_path / "c", embeddings=HashEmbeddings())


def test_ingestao_sem_chave_da_erro_claro(tmp_path, monkeypatch):
    monkeypatch.delenv("HUGGINGFACEHUB_API_TOKEN", raising=False)
    monkeypatch.delenv("HF_TOKEN", raising=False)
    with pytest.raises(ValueError, match="HUGGINGFACEHUB_API_TOKEN"):
        rag.ingest(folder=tmp_path, persist=tmp_path / "c")


# ------------------------------------------------------------ degradação
def test_retriever_sem_banco_devolve_vazio(tmp_path):
    contexto = rag.retrieve_context(
        "entrega sábado?", embeddings=HashEmbeddings(), persist=tmp_path / "sem-banco"
    )
    assert contexto == ""


def test_retriever_sem_chave_devolve_vazio(monkeypatch):
    monkeypatch.delenv("HUGGINGFACEHUB_API_TOKEN", raising=False)
    monkeypatch.delenv("HF_TOKEN", raising=False)
    assert rag.get_embeddings() is None
    assert rag.retrieve_context("entrega sábado?") == ""


def test_retriever_com_erro_devolve_vazio(indexed):
    _data, persist, _total = indexed

    class EmbeddingsQuebrados(Embeddings):
        def embed_documents(self, texts):
            raise RuntimeError("API fora do ar")

        def embed_query(self, text):
            raise RuntimeError("API fora do ar")

    assert rag.retrieve_context("oi", embeddings=EmbeddingsQuebrados(), persist=persist) == ""


# ------------------------------------------------- prompt: contexto+hist.
def _fake_groq(monkeypatch, captured):
    from langchain_core.messages import AIMessage
    from langchain_core.runnables import RunnableLambda

    def responder(prompt):
        captured["prompt"] = prompt.to_string()
        return AIMessage(content="Resposta da IA falsa.")

    monkeypatch.setenv("GROQ_API_KEY", "chave-falsa-de-teste")
    monkeypatch.setattr("langchain_groq.ChatGroq", lambda **kwargs: RunnableLambda(responder))


def test_prompt_recebe_contexto_do_rag_e_historico(monkeypatch):
    captured = {}
    _fake_groq(monkeypatch, captured)
    monkeypatch.setattr(bot_module, "retrieve_context", lambda q: "[trecho de faq.txt]\nEntrega no sábado até 14h.")
    resposta = bot_module.ai_reply(
        "e no sábado?",
        history_text="Cliente: vocês entregam?\nAtendente: Entregamos sim.",
    )
    assert resposta == "Resposta da IA falsa."
    assert "Entrega no sábado até 14h." in captured["prompt"]
    assert "Cliente: vocês entregam?" in captured["prompt"]
    assert "e no sábado?" in captured["prompt"]


def test_prompt_sem_contexto_nem_historico_continua_funcionando(monkeypatch):
    captured = {}
    _fake_groq(monkeypatch, captured)
    monkeypatch.setattr(bot_module, "retrieve_context", lambda q: "")
    resposta = bot_module.ai_reply("vocês entregam no sábado?")
    assert resposta == "Resposta da IA falsa."
    assert "(nenhum documento consultado)" in captured["prompt"]
    assert "(início da conversa)" in captured["prompt"]


# --------------------------------------------------------------- histórico
def test_historico_montado_do_payload_da_api(monkeypatch):
    # A API do WAHA devolve da mensagem mais nova para a mais antiga.
    payload = [
        {"body": "e no sábado?", "fromMe": False, "timestamp": 300},
        {"body": "Entregamos sim, em 2 dias úteis.", "fromMe": True, "timestamp": 200},
        {"body": "vocês entregam?", "fromMe": False, "timestamp": 100},
        {"body": "", "fromMe": False, "timestamp": 50},  # mídia sem texto: fora
    ]
    mock_get = MagicMock()
    mock_get.return_value.json.return_value = payload
    mock_get.return_value.raise_for_status.return_value = None
    monkeypatch.setattr("services.waha.requests.get", mock_get)

    historico = fetch_history("5511@c.us", "default", current_message="e no sábado?")
    assert historico == (
        "Cliente: vocês entregam?\n"
        "Atendente: Entregamos sim, em 2 dias úteis."
    )  # ordem cronológica e sem repetir a pergunta atual
    url = mock_get.call_args.args[0]
    assert "/api/default/chats/5511@c.us/messages" in url


def test_historico_indisponivel_devolve_vazio(monkeypatch):
    import requests

    monkeypatch.setattr(
        "services.waha.requests.get",
        MagicMock(side_effect=requests.ConnectionError("WAHA fora do ar")),
    )
    assert fetch_history("5511@c.us", "default") == ""


# ----------------------------------------------------------------- typing
def test_start_e_stop_typing_chamam_a_api(monkeypatch):
    mock_post = MagicMock()
    mock_post.return_value.raise_for_status.return_value = None
    monkeypatch.setattr("services.waha.requests.post", mock_post)
    start_typing("5511@c.us", "default")
    stop_typing("5511@c.us", "default")
    urls = [call.args[0] for call in mock_post.call_args_list]
    assert urls[0].endswith("/api/startTyping")
    assert urls[1].endswith("/api/stopTyping")
    assert mock_post.call_args_list[0].kwargs["json"] == {
        "session": "default", "chatId": "5511@c.us"
    }


def test_typing_com_erro_nao_levanta(monkeypatch):
    import requests

    monkeypatch.setattr(
        "services.waha.requests.post",
        MagicMock(side_effect=requests.ConnectionError("WAHA fora do ar")),
    )
    start_typing("5511@c.us", "default")  # não pode levantar exceção
    stop_typing("5511@c.us", "default")


# ---------------------------------------------- integração com o webhook
def test_menu_continua_sem_ia_e_sem_typing(client, sent, monkeypatch):
    monkeypatch.setenv("CHANNEL", "waha")
    monkeypatch.setenv("GROQ_API_KEY", "chave-falsa-de-teste")
    chamadas = []
    monkeypatch.setattr("app.start_typing", lambda *a: chamadas.append("typing"))
    monkeypatch.setattr("app.ai_reply", lambda *a, **k: chamadas.append("ia") or "x")
    response = post_webhook(client, body="oi")
    assert response.status_code == 200
    assert chamadas == []  # menu responde direto
    assert "1 - Sobre a empresa" in sent_text(sent)


def test_texto_livre_mostra_typing_e_chama_ia_com_historico(client, sent, monkeypatch):
    monkeypatch.setenv("CHANNEL", "waha")
    monkeypatch.setenv("GROQ_API_KEY", "chave-falsa-de-teste")
    eventos = []

    def fake_ai(message, history_text=""):
        eventos.append(("ia", message, history_text))
        return "Entregamos no sábado até às 14h."

    monkeypatch.setattr("app.start_typing", lambda c, s: eventos.append(("start", c)))
    monkeypatch.setattr("app.stop_typing", lambda c, s: eventos.append(("stop", c)))
    monkeypatch.setattr("app.ai_reply", fake_ai)
    response = post_webhook(client, body="vocês entregam no sábado?")
    assert response.status_code == 200
    assert [e[0] for e in eventos] == ["start", "ia", "stop"]
    assert eventos[1][2] == ""  # primeira conversa: sem histórico ainda
    assert sent_text(sent) == "Entregamos no sábado até às 14h."


def test_sem_chave_da_groq_nao_finge_typing(client, sent, monkeypatch):
    monkeypatch.setenv("CHANNEL", "waha")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    eventos = []
    monkeypatch.setattr("app.start_typing", lambda *a: eventos.append("typing"))
    response = post_webhook(client, body="vocês entregam no sábado?")
    assert response.status_code == 200
    assert eventos == []
    assert "Não encontrei essa informação" in sent_text(sent)
