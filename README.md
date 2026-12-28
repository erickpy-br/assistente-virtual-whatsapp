# WPP_BOT_AI

Atendimento no WhatsApp com Flask + WAHA + IA (LangChain/Groq). A empresa é
configurada por variáveis de ambiente. O webhook autentica eventos com HMAC
SHA-512, responde mensagens de texto recebidas e grava os IDs processados em
SQLite para não responder duas vezes quando o WAHA reenvia um evento.

## Como o bot responde

1. **Menu por palavras-chave** — `oi` mostra as opções; `1` sobre a empresa,
   `2` horários, `3` produtos/serviços, `4`/`equipe` pede atendimento humano.
2. **Texto livre vai para a IA** — qualquer outra pergunta é respondida pelo
   modelo Llama na Groq (via LangChain), usando os dados `COMPANY_*` do `.env`
   como contexto. Isso exige `GROQ_API_KEY` preenchida.
3. **Fallback** — sem chave da Groq, ou se a IA falhar, o cliente recebe a
   mensagem padrão pedindo para enviar *oi* ou *equipe*. O bot nunca fica
   mudo por causa da IA.

Limites desta etapa (parte 1): a IA **não tem memória** da conversa (cada
mensagem é respondida sozinha) e **não lê documentos** — ela só sabe o que
está nos `COMPANY_*` (ou no `AI_SYSTEM_PROMPT`). Memória e RAG são a parte 2.
Também não há agendamento, catálogo com estoque, pagamento nem painel
administrativo.

## Requisitos

- Docker Desktop instalado e iniciado.
- Uma conta e um número de WhatsApp para conectar à sessão.
- (Opcional, para a IA) Uma chave gratuita da Groq: crie em
  <https://console.groq.com> em **API Keys**.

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
6. Suba os serviços:

   ```powershell
   docker compose up --build -d
   ```

7. Acesse o painel WAHA em <http://localhost:3000/dashboard>. Entre com o
   usuário e a senha configurados no `.env` e use o valor de `WAHA_API_KEY`
   quando o painel solicitar a chave da API.
8. Inicie a sessão `default` no painel e escaneie o QR code pelo WhatsApp em
   **Configurações > Aparelhos conectados**. Aguarde a sessão ficar conectada.
9. Envie uma mensagem de outro número para o WhatsApp conectado. Experimente
   `oi`, `1`, `2`, `3`, `equipe` e uma pergunta livre, por exemplo
   "vocês atendem no sábado?".
10. Confira saúde e logs:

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

Eles cobrem: health, HMAC inválido, eventos ignorados, mensagem própria
(fromMe), grupo/broadcast, as opções do menu, texto livre com IA, fallback
sem chave, erro da IA, mensagem duplicada e falha de envio.

## Estrutura do projeto

```
app.py                  # Flask: webhook, HMAC, filtros, dedupe, escolha da resposta
services/menu.py        # respostas fixas do menu (oi/1/2/3/equipe) + fallback
services/waha.py        # cliente da API do WAHA (enviar texto)
services/bot.py         # IA: LangChain + ChatGroq (prompt -> modelo -> texto)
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
- Dados de sessão da WAHA ficam em `sessions/`; a base SQLite fica em `data/`.
- `docker compose down -v` não é necessário e não deve ser usado para a rotina normal.
- Em `docker-compose.yml`, o WAHA está usando `latest` para facilitar a primeira execução. Antes de produção, fixe uma versão testada, configure backup, HTTPS/reverse proxy e monitore as atualizações.
- Esta etapa configura **uma empresa por instalação**. Para atender várias empresas, a próxima etapa deve criar cadastro/autenticação de tenants, banco de dados relacional com isolamento por empresa e sessões WAHA distintas por cliente.
