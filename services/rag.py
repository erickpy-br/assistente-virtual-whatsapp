"""RAG da parte 2: responder usando os documentos da empresa.

RAG (Retrieval-Augmented Generation) NÃO treina o modelo. A ideia é mais
simples: antes de perguntar para a IA, a gente procura nos documentos da
empresa os trechos mais parecidos com a pergunta e cola esses trechos no
prompt, como uma "cola" que a IA pode consultar. Se o documento mudar,
basta rodar a ingestão de novo — o modelo continua o mesmo.

O caminho do documento até a resposta tem quatro peças:

1. Loader: lê os arquivos de data/ (PDF, TXT e CSV) e vira texto.
2. Chunk: quebra o texto em pedaços (chunks) com um pouco de sobreposição
   (overlap), para nenhuma frase importante ficar cortada no meio.
3. Embedding: transforma cada pedaço numa lista de números (vetor) que
   representa o *significado* do texto. Textos parecidos geram vetores
   parecidos — é assim que a busca acha o trecho certo mesmo sem a
   pergunta usar as mesmas palavras do documento.
4. Chroma: o banco vetorial que guarda os vetores e faz a busca por
   semelhança. Fica persistido num volume do Docker (chroma_data).

Quem gera os embeddings é a API gratuita do Hugging Face (não baixa modelo
nenhum no seu PC e não precisa de GPU): basta a chave
HUGGINGFACEHUB_API_TOKEN no .env. Sem chave, sem documentos ou sem banco
vetorial, `retrieve_context` devolve "" e a IA responde como na parte 1 —
o RAG nunca pode derrubar o atendimento.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

logger = logging.getLogger("wpp_bot")

# Modelo de embeddings multilíngue (entende português), servido pela API do
# Hugging Face. Dá para trocar no .env com EMBEDDING_MODEL — mas atenção:
# trocar o modelo exige rodar a ingestão de novo, porque os vetores antigos
# foram gerados por outro modelo e não são comparáveis.
DEFAULT_EMBEDDING_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
COLLECTION_NAME = "wpp_bot_documentos"
SUPPORTED_SUFFIXES = {".pdf", ".txt", ".csv"}


def data_dir() -> Path:
    """Pasta dos documentos da empresa (a mesma data/ do projeto)."""
    return Path(os.getenv("DATA_DIR", str(Path(__file__).parent.parent / "data")))


def chroma_dir() -> Path:
    """Pasta onde o Chroma guarda o banco vetorial (volume no Docker)."""
    return Path(os.getenv("CHROMA_DIR", str(Path(__file__).parent.parent / "chroma_data")))


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        logger.warning("%s inválido no .env; usando %s", name, default)
        return default


# --------------------------------------------------------------------------
# 1) Loaders: arquivo -> texto (Document do LangChain)
# --------------------------------------------------------------------------
def load_documents(folder: Path | None = None) -> list:
    """Lê todos os PDF/TXT/CSV de `folder` e devolve uma lista de Document.

    Arquivo com problema é pulado com aviso no log, em vez de travar a
    ingestão inteira por causa de um PDF corrompido.
    """
    folder = Path(folder) if folder is not None else data_dir()
    if not folder.is_dir():
        logger.warning("Pasta de documentos não existe: %s", folder)
        return []

    from langchain_community.document_loaders import CSVLoader, PyPDFLoader, TextLoader

    loaders = {
        ".pdf": lambda path: PyPDFLoader(str(path)),
        ".txt": lambda path: TextLoader(str(path), encoding="utf-8"),
        ".csv": lambda path: CSVLoader(str(path), encoding="utf-8"),
    }

    documents = []
    for path in sorted(folder.iterdir()):
        if not path.is_file() or path.suffix.lower() not in SUPPORTED_SUFFIXES:
            continue
        try:
            loaded = loaders[path.suffix.lower()](path).load()
        except Exception:
            logger.exception("Não consegui ler %s; pulando esse arquivo", path.name)
            continue
        for document in loaded:
            # Guarda de onde veio o trecho: ajuda a depurar e a citar a fonte.
            document.metadata["source"] = path.name
            if document.page_content.strip():
                documents.append(document)
    return documents


# --------------------------------------------------------------------------
# 2) Chunks: texto grande -> pedaços com overlap
# --------------------------------------------------------------------------
def split_documents(documents: list) -> list:
    """Quebra os documentos em pedaços de ~1000 caracteres, com overlap.

    O overlap (150 caracteres repetidos entre um pedaço e o próximo) evita
    que uma informação que cai bem na fronteira dos pedaços se perca.
    Dá para ajustar com CHUNK_SIZE e CHUNK_OVERLAP no .env.
    """
    from langchain_text_splitters import RecursiveCharacterTextSplitter

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=_env_int("CHUNK_SIZE", 1000),
        chunk_overlap=_env_int("CHUNK_OVERLAP", 150),
    )
    return splitter.split_documents(documents)


# --------------------------------------------------------------------------
# 3) Embeddings: texto -> vetor, via API do Hugging Face
# --------------------------------------------------------------------------
def get_embeddings():
    """Cliente de embeddings do Hugging Face, ou None sem chave configurada."""
    token = (
        os.getenv("HUGGINGFACEHUB_API_TOKEN", "").strip()
        or os.getenv("HF_TOKEN", "").strip()
    )
    if not token:
        return None
    from langchain_huggingface import HuggingFaceEndpointEmbeddings

    return HuggingFaceEndpointEmbeddings(
        model=os.getenv("EMBEDDING_MODEL", "").strip() or DEFAULT_EMBEDDING_MODEL,
        huggingfacehub_api_token=token,
    )


# --------------------------------------------------------------------------
# 4) Chroma: guardar os vetores (ingestão) e buscar depois (retriever)
# --------------------------------------------------------------------------
def ingest(folder: Path | None = None, persist: Path | None = None, embeddings=None) -> int:
    """(Re)cria o banco vetorial a partir dos documentos de data/.

    Devolve quantos pedaços (chunks) foram indexados. Levanta ValueError
    com mensagem clara quando falta documento ou chave — quem chama é o
    script ingest.py, que mostra o erro para você no terminal.

    A ingestão sempre recria a coleção do zero: assim, documento apagado
    ou alterado não deixa trecho velho respondendo pelo bot.
    """
    embeddings = embeddings if embeddings is not None else get_embeddings()
    if embeddings is None:
        raise ValueError(
            "Falta a chave do Hugging Face: preencha HUGGINGFACEHUB_API_TOKEN "
            "no .env (chave gratuita em https://huggingface.co/settings/tokens)."
        )
    documents = load_documents(folder)
    if not documents:
        raise ValueError(
            "Nenhum documento legível em data/. Coloque arquivos .pdf, .txt "
            "ou .csv lá dentro e rode a ingestão de novo."
        )
    chunks = split_documents(documents)
    persist = Path(persist) if persist is not None else chroma_dir()
    persist.mkdir(parents=True, exist_ok=True)

    from langchain_chroma import Chroma

    # Apaga a coleção antiga (se existir) para não misturar documento velho.
    old = Chroma(
        collection_name=COLLECTION_NAME,
        embedding_function=embeddings,
        persist_directory=str(persist),
    )
    try:
        old.delete_collection()
    except Exception:
        pass  # primeira ingestão: ainda não há coleção para apagar

    Chroma.from_documents(
        documents=chunks,
        embedding=embeddings,
        collection_name=COLLECTION_NAME,
        persist_directory=str(persist),
    )
    logger.info("Ingestão concluída: %s pedaços indexados", len(chunks))
    return len(chunks)


def retrieve_context(question: str, embeddings=None, persist: Path | None = None) -> str:
    """Trechos dos documentos mais parecidos com a pergunta, prontos pro prompt.

    Devolve "" quando não há chave, não há banco vetorial ou algo falha —
    nesse caso a IA responde como na parte 1, sem contexto. RAG é um
    reforço, nunca um ponto único de falha do atendimento.
    """
    try:
        embeddings = embeddings if embeddings is not None else get_embeddings()
        if embeddings is None:
            return ""
        persist = Path(persist) if persist is not None else chroma_dir()
        if not persist.is_dir() or not any(persist.iterdir()):
            logger.info("Banco vetorial ainda não existe; rode a ingestão (ingest.py)")
            return ""

        from langchain_chroma import Chroma

        store = Chroma(
            collection_name=COLLECTION_NAME,
            embedding_function=embeddings,
            persist_directory=str(persist),
        )
        results = store.similarity_search(question, k=_env_int("RAG_TOP_K", 4))
    except Exception:
        logger.exception("Falha ao buscar contexto no RAG; seguindo sem contexto")
        return ""

    parts = []
    for document in results:
        text = document.page_content.strip()
        if text:
            source = document.metadata.get("source", "documento")
            parts.append(f"[trecho de {source}]\n{text}")
    return "\n\n".join(parts)
