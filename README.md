# WPP_BOT_AI — versão OFICIAL (WhatsApp Cloud API da Meta)

O mesmo assistente das partes 1 e 2 (menu + IA com RAG + histórico), agora
rodando na **API oficial do WhatsApp** em vez do WAHA. O cérebro não mudou;
mudou a "tomada": quem entrega e recebe as mensagens é a própria Meta.

> **Honestidade primeiro:** este código foi testado com testes automatizados
> e mocks (80 testes, sem rede). Ele **ainda não foi testado ao vivo** contra
> a Meta, a Groq ou o Hugging Face, porque isso exige as suas contas e
> chaves. O checklist no fim deste README começa pelo número de teste
> gratuito da Meta (sem cartão) — é por ele que você valida tudo, antes de
> pensar em produção ou em vender para alguém.

## Cloud API (oficial) × WAHA (não oficial)

| | Cloud API (esta versão) | WAHA (partes 1/2) |
|---|---|---|
| O que é | API oficial da Meta; ela hospeda o WhatsApp | Automação sobre o WhatsApp Web (QR Code) |
| Risco de ban do número | Baixo no atendimento receptivo (é o caminho oficial) | Real: número pode cair sem aviso |
| Custo | Por mensagem entregue (centavos; ver seção Custos) | "Grátis", mas o risco é o custo escondido |
| Janela de 24h | Sim: texto livre só em 24h; fora, template aprovado | Não existe (envia o que quiser — até cair) |
| Disparo para lista fria / grupos | Não existe (e é bom que não exista) | Existe — e é o que mais derruba número |
| Histórico da conversa | Você guarda (SQLite nosso, `data/history.sqlite3`) | Buscava na API do WAHA |
| "Digitando..." | Existe, junto da marcação de lida (tracinhos azuis), até 25s | `startTyping`/`stopTyping` separados |
| Infra | Só o container `api`; webhook precisa de HTTPS público | Container WAHA + sessão/QR que pode cair |
| Para vender mensalidade | É o produto vendável: estável, número protegido | Só para validar piloto, com risco declarado |

Minha opinião crítica, curta: **não venda disparo em massa.** Nem nesta
versão (a Meta cobra caro por marketing e pune abuso), nem no WAHA (derruba
o número do cliente e ele culpa você). O que se vende é atendimento que
nunca fica sem resposta — cliente chamou, bot respondeu. É também o uso
mais barato da API oficial.

## Como o bot responde (igual às partes 1/2)

1. **Menu por palavras-chave** — `oi` mostra as opções; `1` sobre a empresa,
   `2` horários, `3` produtos/serviços, `4`/`equipe` pede atendimento humano.
2. **Texto livre vai para a IA** — Groq (LangChain) com os dados `COMPANY_*`,
   os trechos dos documentos da empresa (RAG) e as últimas mensagens da
   conversa (histórico em SQLite nosso). Enquanto a IA pensa, o cliente vê
   "digitando...". Exige `GROQ_API_KEY`; o RAG exige também
   `HUGGINGFACEHUB_API_TOKEN` e a ingestão dos documentos.
3. **Fallback** — sem chave da Groq, ou se a IA falhar, vale a mensagem
   padrão pedindo *oi* ou *equipe*. O bot nunca fica mudo por causa da IA.
4. **Áudio/imagem/etc.** — resposta educada configurável (`NON_TEXT_REPLY`)
   pedindo texto. Reação (👍 numa mensagem) é ignorada em silêncio.

Proteções: webhook assinado (HMAC SHA-256 com o App Secret — sem
`META_APP_SECRET` no `.env`, o bot rejeita tudo), dedupe por ID da mensagem
(reentrega da Meta não responde duas vezes) e janela de 24h respeitada no
envio de texto livre.

### Os dois canais (`CHANNEL`)

- `CHANNEL=cloud` (padrão): só a rota oficial `/webhook/cloud` fica ativa e
  o Docker sobe **só a api** (sem WAHA).
- `CHANNEL=waha`: comportamento das partes 1/2, rota `/chatbot/webhook/`, e
  o WAHA sobe com o profile: `docker compose --profile waha up --build -d`.

Um número, um canal. O histórico é o mesmo SQLite nos dois (na Cloud API
não existe busca de histórico, então unificamos). Efeito colateral honesto:
mensagem que um atendente humano mandar manualmente pelo celular **não**
entra no histórico que a IA enxerga.

## Requisitos

- Docker Desktop instalado e iniciado.
- Uma conta no Facebook (para criar a conta de desenvolvedor na Meta).
  Para o teste: **sem cartão, sem empresa registrada, sem custo**.
- (Opcional, IA) Chave gratuita da Groq: <https://console.groq.com> → API Keys.
- (Opcional, RAG) Chave gratuita do Hugging Face:
  <https://huggingface.co/settings/tokens> (permissão de leitura).

## Passo a passo — teste gratuito na Meta (Windows / PowerShell)

### 1. Criar o app na Meta e pegar o número de teste

1. Acesse <https://developers.facebook.com> e registre-se como desenvolvedor
   com sua conta do Facebook.
2. **Meus apps → Criar app**. Escolha o caso de uso de WhatsApp / tipo
   **Business** (as telas da Meta mudam de nome de tempos em tempos; procure
   por "WhatsApp" e "Business"). Vincule a um portfólio empresarial — se não
   tiver um, a Meta cria na hora.
3. Dentro do app, adicione o produto **WhatsApp** (botão "Configurar" /
   "Set up"). A Meta cria uma conta WhatsApp Business de teste para você.
4. Abra **WhatsApp → API Setup** (ou "Configuração da API" / "Getting
   started"). Nessa tela estão as quatro coisas do teste:
   - o **número de teste** que a Meta empresta (é dele que o bot "fala");
   - o **Phone Number ID** (um número comprido — NÃO é o telefone);
   - o **WhatsApp Business Account ID** (WABA ID);
   - o **token de acesso temporário** (dura ~24h; é normal expirar).
5. Ainda na API Setup, em **"To" / destinatários**, adicione o **seu**
   celular (com DDI 55) e confirme com o código que chegar no WhatsApp.
   O número de teste só conversa com até **5 destinatários cadastrados** —
   é a "allowlist" do teste. Sem cadastrar, nada chega.
6. Pegue também o **App Secret**: no app, **Configurações → Básico**
   (Settings → Basic). Ele assina os webhooks; guarde como senha.

### 2. Configurar o projeto

Abra o PowerShell nesta pasta e crie seu `.env`:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

Preencha (sem compartilhar esse arquivo com ninguém, nem comigo):

- `CHANNEL=cloud`
- `META_ACCESS_TOKEN=` token temporário da API Setup
- `META_PHONE_NUMBER_ID=` Phone Number ID da API Setup
- `META_WABA_ID=` WhatsApp Business Account ID
- `META_APP_SECRET=` App Secret (Configurações → Básico)
- `META_VERIFY_TOKEN=` uma palavra secreta que **você inventa**; gere com
  `python -c "import secrets; print(secrets.token_hex(16))"` — você vai
  colar o mesmo valor no cadastro do webhook (passo 4).
- `COMPANY_NAME/DESCRIPTION/HOURS/SERVICES` com os dados da empresa de teste.
- (Opcional) `GROQ_API_KEY` e `HUGGINGFACEHUB_API_TOKEN` para IA + RAG.
  Para o primeiro teste, pode deixar vazio: menu e fallback já provam o fluxo.

### 3. Subir o bot (só a api, sem WAHA)

```powershell
docker compose up --build -d
Invoke-RestMethod http://localhost:5000/health
docker compose logs -f api
```

O `/health` deve responder `status: ok` e `channel: cloud`.

### 4. Expor o webhook com um túnel HTTPS (só para teste)

A Meta só entrega webhook em endereço **HTTPS público**. Seu PC em casa não
tem um, então usamos um túnel temporário que aponta um endereço público
para o seu `localhost:5000`:

- **ngrok** (<https://ngrok.com>): instale, crie conta gratuita, rode
  `ngrok http 5000` e copie a URL `https://....ngrok...` que ele mostra.
- **cloudflared** (Cloudflare Tunnel): `cloudflared tunnel --url http://localhost:5000`.

> **Risco de deixar aberto:** enquanto o túnel estiver de pé, qualquer um
> com a URL alcança seu bot local. A assinatura do webhook protege o POST
> (sem o App Secret, rejeita), mas túnel é ferramenta de teste: feche
> (Ctrl+C) quando terminar e nunca use como "produção". Em produção, o bot
> mora num servidor com HTTPS de verdade.

### 5. Cadastrar o webhook na Meta

1. No app: **WhatsApp → Configuration** (Configuração) → **Webhook** → Editar.
2. **Callback URL:** `https://SUA-URL-DO-TUNEL/webhook/cloud`
3. **Verify token:** o mesmo valor de `META_VERIFY_TOKEN` do seu `.env`.
4. Clique em **Verify and Save**. A Meta faz um GET de verificação; se o
   token bater, ela salva. Se der erro, veja "Erros comuns" abaixo.
5. Em **Webhook fields**, clique em **Manage** e assine o campo
   **`messages`**. Sem assinar, a Meta não manda mensagem nenhuma
   (confirmações de entrega/leitura vêm no mesmo campo e o bot ignora).

### 6. Testar o `hello_world` e conversar

Na própria tela **API Setup** há um painel para enviar a primeira mensagem:
o template `hello_world` (já vem aprovado em toda conta nova) do número de
teste para o seu celular cadastrado. Envie por lá primeiro — se chegar, o
número/token/destinatário estão certos, independente do nosso código.

Se quiser testar pela linha de comando (PowerShell), o mesmo envio é:

```powershell
$headers = @{ Authorization = "Bearer SEU_TOKEN_TEMPORARIO" }
$body = @{
  messaging_product = "whatsapp"
  to = "5511999999999"          # seu número cadastrado, com DDI
  type = "template"
  template = @{ name = "hello_world"; language = @{ code = "en_US" } }
} | ConvertTo-Json -Depth 5
Invoke-RestMethod -Method Post -Uri "https://graph.facebook.com/v27.0/SEU_PHONE_NUMBER_ID/messages" -Headers $headers -ContentType "application/json" -Body $body
```

Depois, **responda** a essa mensagem no seu WhatsApp (ou mande uma nova para
o número de teste) com `oi`. O caminho completo é: seu celular → Meta →
webhook (túnel) → nosso Flask → menu → Graph API → seu celular. Experimente
`1`, `2`, `3`, `equipe`, um áudio (resposta educada) e, com a Groq ligada,
uma pergunta livre. Acompanhe com `docker compose logs -f api`.

### 7. (Opcional) Ligar o RAG

Coloque os documentos da empresa (PDF/TXT/CSV) em `data/` (já vem um
`faq-exemplo.txt` fictício — apague quando colocar os reais), preencha
`HUGGINGFACEHUB_API_TOKEN` e rode a ingestão:

```powershell
docker compose run --rm api python ingest.py
```

Rode de novo toda vez que trocar documento ou `EMBEDDING_MODEL`.

## Produção (quando for para valer, com cliente)

O teste acima prova o fluxo. Produção é outra etapa, nesta ordem:

1. **Portfólio empresarial** da empresa (Meta Business) sob controle dela —
   não no seu perfil pessoal, não no de uma agência. Quem paga a
   mensalidade precisa ser dono do ativo.
2. **Número real**: um número novo dedicado à API, ou o número atual do app
   WhatsApp Business via **coexistência** (mesmo número no celular e na API,
   histórico sincronizado — menor atrito para cliente pequeno). Registrar o
   número e aprovar o **nome de exibição** (o nome que o cliente vê).
3. **Token permanente**: o temporário expira em ~24h. Em **Configurações do
   negócio → Usuários → Usuários do sistema**, crie um System User, atribua o
   app e a conta WhatsApp, e gere token com as permissões
   `whatsapp_business_messaging` e `whatsapp_business_management`. Esse é o
   `META_ACCESS_TOKEN` de produção. Nunca cole token em chat, Git ou print.
4. **Forma de pagamento** cadastrada na conta WhatsApp (cartão da empresa,
   idealmente). Sem pagamento, a entrega para quando acabam as mensagens
   gratuitas do mês.
5. **Verificação da empresa** (documentos da empresa no Meta Business):
   não é obrigatória para começar, mas sobe os limites — portfólio novo
   começa em **250 contatos únicos/24h** fora da janela e sobe para
   **2.000** (depois 10 mil, 100 mil) com verificação e boa qualidade.
   Para atendimento receptivo de lojinha, 250 já sobra.
6. **Templates + opt-in**: fora da janela de 24h, só template aprovado, e só
   para quem autorizou receber (opt-in registrado). Crie templates de
   utilidade (confirmação, lembrete) no Gerenciador do WhatsApp e espere a
   aprovação antes de usar. Exemplo de envio pelo código:

   ```python
   from services.cloud import send_template
   # Template "confirmacao_pedido" aprovado, com {{1}} = nome, {{2}} = pedido
   send_template("5511999999999", "confirmacao_pedido", "pt_BR", ["Ana", "1234"])
   ```

   Para reabrir conversa automaticamente quando um texto livre cair fora da
   janela, configure `REOPEN_TEMPLATE_NAME` no `.env` (com opt-in!).
7. **Hospedagem de verdade**: servidor com HTTPS (não o PC de casa, não
   túnel), backup da pasta `data/` (histórico é dado de cliente), logs e
   algum monitoramento — bot fora do ar no sábado vira ligação para você.

## Custos no Brasil (dez/2026 — confira a tabela vigente antes de fechar)

A Meta cobra por mensagem **entregue pela empresa**; o que o cliente
escreve é grátis.

| Categoria | Preço | Uso |
|---|---|---|
| Serviço (resposta livre em 24h) | R$ 0,035 — primeiras 1.000/mês grátis por número | o bot respondendo quem chamou |
| Utilidade (template) | R$ 0,035 | confirmação, lembrete, rastreio |
| Autenticação (template) | R$ 0,035 | código de acesso |
| Marketing (template) | R$ 0,3217 | promoção, reativação (evite vender isso) |

Exemplo: uma lojinha com **3.000 respostas do bot/mês** paga
(3.000 − 1.000) × R$ 0,035 = **R$ 70/mês** para a Meta. Ou seja: para
atendimento receptivo, "oficial é caro" não se sustenta. Caro é marketing
em massa (R$ 321,70 por mil disparos).

Como repassar: o mais limpo é o **cartão do cliente cadastrado na Meta**
(ele vê a fatura dele) e sua mensalidade cobrindo instalação, suporte e
melhoria. Se você centralizar, repasse com margem declarada em contrato —
preço da Meta muda por trimestre, e quem absorve a mudança sem contrato é
você.

## Erros comuns

| Sintoma | Causa provável | O que fazer |
|---|---|---|
| Webhook não verifica ("couldn't validate") | URL errada, túnel fechado, verify token diferente do `.env`, ou bot fora do ar | Confira `Invoke-RestMethod http://localhost:5000/health`, a URL terminando em `/webhook/cloud` e o token idêntico dos dois lados |
| Mensagem não chega no bot | Campo `messages` não assinado, ou app em modo de desenvolvimento sem os papéis certos | Assine `messages` em Webhook fields; confira os logs do túnel |
| Bot recebe mas não responde | Token expirado (temporário dura ~24h) ou Phone Number ID errado | Log da api mostra o erro da Meta; gere token novo (produção: System User) |
| Erro ao enviar para um número no teste | Destinatário fora da allowlist (máx. 5) do número de teste | Cadastre e confirme o número na API Setup |
| `hello_world` não chega | Número de destino sem DDI, ou não cadastrado | Use formato `55` + DDD + número, cadastrado na API Setup |
| Template rejeitado / erro 132001 | Nome/idioma diferente do aprovado, ou ainda em análise | Confira nome exato e idioma no Gerenciador do WhatsApp; espere aprovar |
| Erro de janela fechada (131047) | Texto livre fora das 24h | Só template aprovado reabre; ver `REOPEN_TEMPLATE_NAME` |
| Webhook retorna 403 no log | Assinatura inválida: `META_APP_SECRET` errado/vazio | Copie o App Secret de Configurações → Básico; sem ele o bot rejeita tudo de propósito |
| Respondeu ontem, hoje parou | Token temporário expirou (clássico) | Gere outro na API Setup; em produção, token de System User |

## LGPD e o histórico

Conversa de cliente final é dado pessoal. O histórico fica em
`data/history.sqlite3` no servidor da empresa: número, texto e hora, só
para o atendimento funcionar (memória da IA + janela de 24h). Regras
práticas para vender sem dor de cabeça:

- Contrato simples com a empresa dizendo a finalidade e quem é dono dos dados.
- Nada de usar conversa de um cliente para atender outro.
- Defina retenção (ex.: apagar histórico com mais de X meses) e cumpra.
- Backup da pasta `data/` com o mesmo cuidado que o banco em si.
- `.env`, tokens e `data/` nunca vão para Git nem são compartilhados.

## Testes automatizados (sem Meta, sem Groq, sem rede)

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
pytest
```

São 80 testes: os herdados das partes 1/2 (menu, RAG com embeddings fake,
histórico/typing do WAHA, webhook WAHA) e os novos da Cloud API com a Graph
API fingida por mock — verificação GET, assinatura válida/inválida/ausente/
sem secret, menu e IA com histórico SQLite + RAG no prompt, statuses
ignorados, não-texto, várias mensagens por payload, dedupe/reentrega,
payloads de texto e template, erro da Graph sem quebrar o webhook, janela
aberta/fechada e template de reabertura, read+typing best-effort e os dois
canais ligando/desligando as rotas.

**O que os testes NÃO provam:** Meta, Groq, Hugging Face e Docker ao vivo.
Isso só o checklist abaixo prova, na sua máquina e na sua conta.

## Estrutura do projeto

```
app.py                  # Flask: canais cloud/waha, dedupe, menu→IA→fallback
ingest.py               # ingestão do RAG (data/ -> banco vetorial)
data/faq-exemplo.txt    # documento FICTÍCIO de exemplo (trocar pelos reais)
services/menu.py        # menu oi/1/2/3/equipe + fallback (intacto da parte 2)
services/rag.py         # RAG: loaders, chunks, embeddings HF, Chroma (intacto)
services/bot.py         # IA: sistema + contexto RAG + histórico + pergunta
services/history.py     # NOVO: histórico próprio + janela 24h (SQLite)
services/cloud.py       # NOVO: Cloud API oficial (envio, template, assinatura, parse)
services/waha.py        # cliente WAHA da parte 2 (intacto; canal opcional)
tests/                  # testes automatizados (pytest, mocks, sem rede)
docker-compose.yml      # api sempre; waha só com --profile waha
Dockerfile.api          # imagem da API Flask (gunicorn)
.env.example            # modelo de configuração (copiar para .env)
```

## Checklist para validar ao vivo (comece pelo gratuito)

- [ ] App criado na Meta + produto WhatsApp + número de teste (sem cartão)
- [ ] Seu celular cadastrado como destinatário (allowlist de 5)
- [ ] `.env` preenchido (token temporário, IDs, App Secret, verify token)
- [ ] `docker compose up --build -d` e `/health` respondendo `channel: cloud`
- [ ] `hello_world` recebido no seu celular pelo painel da API Setup
- [ ] Túnel HTTPS de pé e webhook cadastrado (`/webhook/cloud`) + campo
      `messages` assinado
- [ ] Você mandou `oi` e o bot respondeu o menu; `1`/`2`/`3`/`equipe` ok
- [ ] Áudio enviado → resposta educada pedindo texto
- [ ] (Opcional) Groq ligada: pergunta livre respondida, com "digitando..."
- [ ] (Opcional) RAG: ingestão rodada e pergunta cuja resposta só está no documento
- [ ] Túnel fechado ao terminar o teste
- [ ] Só depois: número real/coexistência, token permanente, pagamento,
      verificação da empresa e template de utilidade aprovado

## Fontes oficiais

Documentação da Meta consultada em dez/2026 (as telas e a versão da Graph
API mudam; confira antes de produzir — esta versão usa a Graph API
**v27.0**, vigente desde 04/11/2026, configurável em `GRAPH_API_VERSION`):

- WhatsApp Cloud API (documentação oficial):
  <https://developers.facebook.com/docs/whatsapp/cloud-api>
- Meta for Developers (criar o app): <https://developers.facebook.com>
- Dentro da documentação acima, procure por: "Send messages" (texto e
  template), "Webhooks" (verificação, assinatura `X-Hub-Signature-256`,
  campo `messages`), "Typing indicators" (read + `typing_indicator`),
  "24-hour customer service window", "Message templates" e o changelog da
  Graph API para a versão vigente.
