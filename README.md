# WPP_BOT_AI

Atendimento no WhatsApp com Flask + WAHA + IA (LangChain/Groq). A empresa é
configurada por variáveis de ambiente. O webhook autentica eventos com HMAC
SHA-512, responde mensagens de texto recebidas e grava os IDs processados em
SQLite para não responder duas vezes quando o WAHA reenvia um evento.

## Como o bot responde

1. **Menu por palavras-chave** — `oi` mostra as opções; `1` sobre a empresa,
   `2` horários, `3` produtos/serviços, `4`/`equipe` pede atendimento humano.
2. **Texto livre vai para a IA** — qualquer outra pergunta é respondida pelo
   modelo Llama na Groq (via LangChain), usando os dados `COMPANY_*` do `.env`,
   os **trechos dos documentos da empresa** mais parecidos com a pergunta
   (RAG, parte 2) e as **últimas mensagens da conversa** (memória). Enquanto
   a IA pensa, o cliente vê "digitando...". Isso exige `GROQ_API_KEY`
   preenchida; o RAG exige também `HUGGINGFACEHUB_API_TOKEN` e a ingestão
   dos documentos (passo 6 abaixo).
3. **Fallback** — sem chave da Groq, ou se a IA falhar, o cliente recebe a
   mensagem padrão pedindo para enviar *oi* ou *equipe*. O bot nunca fica
   mudo por causa da IA.

RAG não treina o modelo: ele procura nos documentos de `data/` os trechos
parecidos com a pergunta e cola esses trechos no prompt, como uma cola que a
IA consulta. Trocou o documento? Rode a ingestão de novo. Sem documentos
indexados ou sem a chave do Hugging Face, a IA responde como na parte 1
(só `COMPANY_*` + histórico). Não há agendamento, catálogo com estoque,
pagamento nem painel administrativo.

## Requisitos

- Docker Desktop instalado e iniciado.
- Uma conta e um número de WhatsApp para conectar à sessão.
- (Opcional, para a IA) Uma chave gratuita da Groq: crie em
  <https://console.groq.com> em **API Keys**.
- (Opcional, para o RAG) Uma chave gratuita do Hugging Face: crie em
  <https://huggingface.co/settings/tokens> (permissão de leitura). Os
  embeddings rodam na API deles — não baixa modelo no seu PC nem precisa
  de GPU. Aviso: a imagem do Docker fica bem maior na parte 2 (o Chroma é
  pesado) e o primeiro build demora mais.

## Implementação passo a passo (Windows / PowerShell)

1. Abra o PowerShell nesta pasta do projeto.
2. Crie seu arquivo local de configuração:

   ```powershell
   if (-not (Test-Path .env)) { Copy-Item .env.example .env }
   ```

   Se `.env` já existir, mantenha-o e confira se contém as variáveis listadas
   em `.env.example`; não substitua seus valores atuais sem fazer uma cópia.

3. Gere três segredos distintos:

   ```powershell
   python -c "import secrets; print(secrets.token_hex(32))"
   ```

   Execute o comando três vezes. Cole os valores em `WAHA_API_KEY`,
   `WAHA_WEBHOOK_SECRET` e `WAHA_DASHBOARD_PASSWORD` no `.env`. Troque também
   o nome `admin` de `WAHA_DASHBOARD_USERNAME` se preferir. Não compartilhe
   nem envie o `.env` para o Git.

4. Personalize `COMPANY_NAME`, `COMPANY_DESCRIPTION`, `COMPANY_HOURS` e
   `COMPANY_SERVICES` no `.env`. Esses textos alimentam o menu **e** o prompt
   da IA, então escreva as informações reais da empresa.
5. Para ligar a IA, cole sua chave em `GROQ_API_KEY` no `.env`. Sem ela o bot
   funciona só com menu + fallback. `GROQ_MODEL` troca o modelo sem mexer no
   código; `AI_SYSTEM_PROMPT` (opcional) substitui a instrução automática da IA.
6. Para ligar o RAG, cole sua chave do Hugging Face em
   `HUGGINGFACEHUB_API_TOKEN` no `.env` e coloque os documentos da empresa
   (PDF, TXT ou CSV) na pasta `data/`. Já vem um `data/faq-exemplo.txt`
   fictício para testar — apague-o quando colocar os documentos reais.
   Depois de subir os serviços (passo 7), rode a ingestão:

   ```powershell
   docker compose run --rm api python ingest.py
   ```

   Rode a ingestão **toda vez** que colocar, trocar ou apagar documento em
   `data/` (e também se trocar `EMBEDDING_MODEL`). Sem ingestão, documento
   novo não é encontrado; com a ingestão, o banco vetorial é recriado do
   zero, então documento apagado para de responder.
7. Suba os serviços:

   ```powershell
   docker compose up --build -d
   ```

8. Acesse o painel WAHA em <http://localhost:3000/dashboard>. Entre com o
   usuário e a senha configurados no `.env` e use o valor de `WAHA_API_KEY`
   quando o painel solicitar a chave da API.
9. Inicie a sessão `default` no painel e escaneie o QR code pelo WhatsApp em
   **Configurações > Aparelhos conectados**. Aguarde a sessão ficar conectada.
10. Envie uma mensagem de outro número para o WhatsApp conectado. Experimente
   `oi`, `1`, `2`, `3`, `equipe` e perguntas livres cuja resposta só existe
   no documento de exemplo, por exemplo "vocês entregam no sábado?",
   "qual o prazo de troca?" e depois "e o reembolso, demora quanto?"
   (a última testa a memória da conversa).
11. Confira saúde e logs:

    ```powershell
    Invoke-RestMethod http://localhost:5000/health
    docker compose logs -f api waha
    ```

## Testes automatizados (sem WhatsApp e sem Groq)

Os testes fingem o WAHA e a IA, então rodam em qualquer máquina com Python:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
pytest
```

Eles cobrem tudo da parte 1 (health, HMAC inválido, eventos ignorados,
mensagem própria, grupo/broadcast, menu, texto livre com IA, fallback sem
chave, erro da IA, duplicada, falha de envio) e o novo da parte 2: quebra
em chunks com overlap, loaders TXT/CSV, ingestão e busca no Chroma com
embeddings fake, documento velho apagado na reingestão, degradação sem
banco/sem chave/com erro, contexto e histórico entrando no prompt,
histórico montado do payload da API do WAHA, start/stop typing e menu
continuando sem IA e sem "digitando...".

## Estrutura do projeto

```
app.py                  # Flask: webhook, HMAC, filtros, dedupe, escolha da resposta
ingest.py               # script de ingestão do RAG (data/ -> banco vetorial)
data/faq-exemplo.txt    # documento FICTÍCIO de exemplo (trocar pelos reais)
services/menu.py        # respostas fixas do menu (oi/1/2/3/equipe) + fallback
services/waha.py        # API do WAHA: enviar texto, typing, histórico
services/rag.py         # RAG: loaders, chunks, embeddings HF, Chroma, retriever
services/bot.py         # IA: sistema + contexto RAG + histórico + pergunta
tests/                  # testes automatizados (pytest)
docker-compose.yml      # serviços waha (3000) e api (5000)
Dockerfile.api          # imagem da API Flask (gunicorn)
.env.example            # modelo de configuração (copiar para .env)
```

## Personalização das respostas

Edite os valores `COMPANY_*` (e, se quiser, `AI_SYSTEM_PROMPT`) no `.env` e
recrie a API:

```powershell
docker compose up -d --build api
```

## Operação

- `docker compose down` para parar os serviços sem apagar sessão ou mensagens processadas.
- Dados de sessão da WAHA ficam em `sessions/`; a base SQLite e os documentos
  ficam em `data/`; o banco vetorial fica no volume `chroma_data`.
- `docker compose down -v` apaga o volume do Chroma (teria que rodar a
  ingestão de novo) e não deve ser usado na rotina normal.
- Em `docker-compose.yml`, o WAHA está usando `latest` para facilitar a primeira execução. Antes de produção, fixe uma versão testada, configure backup, HTTPS/reverse proxy e monitore as atualizações.
- Esta etapa configura **uma empresa por instalação**. Para atender várias empresas, a próxima etapa deve criar cadastro/autenticação de tenants, banco de dados relacional com isolamento por empresa e sessões WAHA distintas por cliente.
