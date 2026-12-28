"""Script de ingestão do RAG: documentos de data/ -> banco vetorial Chroma.

Rode sempre que colocar, trocar ou apagar documento em data/:

    docker compose run --rm api python ingest.py

Ele lê os PDF/TXT/CSV de data/, quebra em pedaços, gera os embeddings
pela API do Hugging Face e (re)cria o banco vetorial no volume
chroma_data. Sem rodar a ingestão, documento novo não é encontrado pela
IA — e documento apagado continuaria respondendo, por isso a ingestão
sempre recria a coleção do zero.
"""

from __future__ import annotations

import logging
import os
import sys

from services.rag import ingest


def main() -> int:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper())
    try:
        total = ingest()
    except ValueError as error:
        # Erro de configuração (sem chave, sem documento): mensagem clara
        # no terminal, sem traceback assustando quem está começando.
        print(f"Não deu para indexar: {error}", file=sys.stderr)
        return 1
    print(f"Pronto: {total} pedaços de documento indexados no banco vetorial.")
    print("Agora suba o bot (docker compose up -d) e teste uma pergunta")
    print("cuja resposta só existe nos documentos de data/.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
