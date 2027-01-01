# Handoff — Continuação do chat com Claude sobre o projeto Media/MedIA

> Atualizado em 2026-10-02 (última sessão: "Sessão de 2026-10-01", logo antes de "Como continuar" - lá estão as mudanças mais recentes e o checklist de validação). Rodadas anteriores: ver "6ª rodada" perto do final. Cole este documento como primeira mensagem em uma nova sessão do Claude (Cowork) para retomar o trabalho de onde parou, incluindo o contexto e as pendências abaixo.
>
> **A partir da 6ª rodada, toda alteração de código feita numa sessão precisa ser documentada aqui** (pedido explícito do Silvan) - não só ao final da sessão.
>
> **Mudança de infraestrutura importante desde a 4ª rodada (registrada abaixo, mas avisando já aqui em cima porque afeta TUDO que este documento diz sobre AWS/Elastic Beanstalk)**: o ambiente `media-dev` foi migrado do AWS Elastic Beanstalk para o **Render** (`render.yaml` na raiz do repo, serviço `media-dev` em dashboard.render.com). Onde as seções abaixo mencionam "Elastic Beanstalk", "`.platform/hooks/predeploy/`" ou variáveis de ambiente configuradas "no Elastic Beanstalk", leia como "no Render" — o mecanismo mudou (ver 5ª rodada), mas a lista de variáveis e o propósito de cada uma continuam os mesmos.

## Contexto do projeto

- **Media / MedIA**: SaaS de saúde (Flask + PostgreSQL) para clínicas/médicos, com assistente de IA para o paciente tirar dúvidas sobre preparo de exames, agora também via WhatsApp.
- Repositório: `https://github.com/silmaroli-arch/media.git`, branch de trabalho `dev`.
- Deploy em AWS Elastic Beanstalk: `media-dev`, `media-qa`, `media-prod` (região `sa-east-1`). Push em `dev` dispara deploy automático no `media-dev` via GitHub Actions (`einaregilsson/beanstalk-deploy@v22`).
- O computador do Silvan tem um processo de auto-commit que sincroniza a pasta local `C:\app\media\src` com o GitHub — arquivos entregues nessa pasta acabam indo para produção sozinhos.
- Sem framework de migração: alterações de schema são feitas manualmente em `migrar_banco.py` (comandos `ALTER TABLE ... ADD/DROP COLUMN IF [NOT] EXISTS`, idempotentes), executados automaticamente a cada deploy via `.platform/hooks/predeploy/01_migrar_banco.sh`.
  - **Cuidado**: o parser desse script quebra o SQL por `;` de forma simples. Comentários no arquivo NÃO podem conter `;` no meio do texto, ou o deploy quebra com `psycopg.errors.SyntaxError`.
- Testes: arquivos `test_*.py` na raiz do repo, executados diretamente com `python test_arquivo.py` (não é pytest) contra um banco Postgres local recriado do zero + `seed.py` (popula dados de demonstração).
- **Nunca** compartilhar o conteúdo do `.env` (chaves Meta/OpenAI/Anthropic/Gemini, string de conexão do banco) fora dos canais seguros da empresa.

## Migração de arquitetura (Fatias 1–6) — concluída em sua maior parte

O sistema passou por uma reformulação profunda: o conceito antigo de "Empresa/Clínica" (tenancy legado) foi **removido por completo** do código. A estrutura "Grupo" (grupo de trabalho compartilhado) é hoje a única entidade organizadora — cobrança, permissões, pacientes, exames, agenda, tudo passa por `Grupo`/`GrupoMembro`/`GrupoConvite`/`GrupoPaciente`.

- **Fatias 1–5**: concluídas. Removidos Financeiro, Prontuário, Agenda com status/confirmação; `Exame`/`PreparoModelo`/`Agendamento`/`PerguntaPendente`/`FaqItem` migrados para `grupo_id`; `Empresa`/`Clinica`/`ClinicaMembro`/`ConviteVinculo` removidos de `app/models.py`. Suíte de testes inteira (42 arquivos) reescrita e passando.
- **Fatia 6 (em andamento)**: desacoplar a criação de conta de usuário da criação automática de um Grupo — hoje todo cadastro solo já nasce com um Grupo "pessoal" invisível nos bastidores; a ideia é isso só passar a existir quando a pessoa de fato convidar alguém.
- **Fatia 7 (WhatsApp)**: frente mais recente e ativa — ver detalhe abaixo.
- Débito técnico conhecido da Fatia 5: a antiga tela de editar membro da equipe (nome/CPF/endereço/CRM) não tem equivalente ainda no fluxo novo baseado em Grupo.

## Fatia 7 — Área de WhatsApp (em andamento — migrada para Meta Cloud API direta)

Objetivo: paciente se identifica e conversa pelo WhatsApp para tirar dúvidas sobre preparo de exame; a equipe responde pelo `/equipe/perguntas` o que a IA não resolveu, e a resposta pode voltar automaticamente pelo WhatsApp.

**Decisão tomada (sessão de 2026-08-24)**: depois de comparar custo/complexidade
(Twilio cobra uma sobretaxa própria por mensagem além da tarifa da Meta; indo direto à
Meta essa sobretaxa some, mas a aplicação passa a lidar sozinha com retry/templates/erros
que a Twilio abstraía), **o Silvan decidiu migrar de Twilio para a Meta Cloud API
direta**. A migração já foi **implementada e testada nesta sessão** (código pronto,
42/42 testes passando) — ver `PLANO_WHATSAPP.md`, seção "Migração para Meta Cloud API
direta", para o detalhe técnico completo. Falta só o Silvan configurar a conta/
credenciais reais na Meta (checklist abaixo) para o recurso voltar a funcionar em
`media-dev` — sem essas variáveis, o envio/recebimento fica pulado (mesmo comportamento
de "falha aberta" que já existia com a Twilio), não quebra o resto do sistema.

### O que já está pronto (lógica de conversa, inalterada pela migração de provedor)

1. **Schema**: `ConversaWhatsapp` (estado da conversa por telefone, expira em 4h), `ChatMensagem.canal`.
2. **Identificação do paciente em duas mensagens**: primeiro CPF (aceita com ou sem máscara, valida só formato — não dígito verificador, pois é busca de cadastro já existente), depois data de nascimento.
3. **Menu de opções dinâmico** (`app/whatsapp_conversa.py`, função `_menu_opcoes`):
   - "1) Ver informações do preparo"
   - "2) Fazer uma pergunta"
   - "3) Trocar de exame" — só aparece se o paciente tiver mais de um exame ativo.
   - **Enquanto o paciente tem uma `PerguntaPendente` sem resposta** (status `pendente` ou `aguardando_aprovacao`), o menu inteiro fica escondido — qualquer mensagem recebe só o aviso "Sua pergunta ainda está sendo respondida pela equipe..." (`_tem_pergunta_pendente`). O menu volta a aparecer normalmente assim que a pergunta é respondida.
4. **Fazer uma pergunta pelo WhatsApp** reaproveita o mesmo motor de IA/FAQ da área web do paciente (`_responder_pergunta`): tenta IA primeiro (fica pendente de aprovação da equipe), depois FAQ cadastrada, depois respostas prontas de alimento/medicamento, por último cria `PerguntaPendente` para resposta manual.
5. **Resposta automática de volta pelo WhatsApp** (`app/whatsapp_envio.py` + `app/routes_medico.py:perguntas_responder`): quando a equipe responde uma pergunta que veio do WhatsApp, tenta mandar a resposta de volta automaticamente pelo mesmo número, agora via Graph API da Meta direto.
   - Usa um **template aprovado na Meta** (`WHATSAPP_META_TEMPLATE_RESPOSTA`) porque o WhatsApp exige template aprovado para mensagens iniciadas pela empresa fora da janela de 24h da última mensagem do paciente. Texto livre só funciona dentro dessa janela — mantido como fallback.
   - **O texto exibido ao paciente quando o template está configurado vem do próprio template aprovado, não do texto livre do código.** O template atual (2 variáveis: `{{1}}`=pergunta, `{{2}}`=resposta) **não inclui o menu**; adicionar o menu exigiria um novo template com 3 variáveis e nova rodada de aprovação (decisão do Silvan: adiado por ora). O paciente volta a ver o menu normalmente na próxima mensagem que mandar depois da resposta.

### O que MUDOU na migração desta sessão (Twilio → Meta direta)

- `app/routes_whatsapp.py` (webhook): agora precisa de handshake **GET** de verificação
  (`hub.mode`/`hub.verify_token`/`hub.challenge`), e valida a assinatura de cada **POST**
  via `X-Hub-Signature-256` (HMAC-SHA256 do corpo cru, com o App Secret) em vez do
  `X-Twilio-Signature` da Twilio. Payload é JSON aninhado
  (`entry[].changes[].value.messages[]`), não mais form-encoded.
- `app/whatsapp_envio.py` (envio): chama `POST /{phone_number_id}/messages` na Graph API
  da Meta direto (usando `requests`, já uma dependência do projeto), em vez do SDK
  `twilio` (removido de `requirements.txt`).
- `app/whatsapp_conversa.py`: `normalizar_telefone_whatsapp` ajustado — a Meta manda o
  remetente como dígitos puros (ex.: `"5527999998888"`), sem o prefixo `"whatsapp:"` que
  a Twilio usava.
- Testes: `test_whatsapp_webhook_assinatura.py` reescrito para o novo formato (GET de
  verificação + POST com HMAC-SHA256); `test_whatsapp_identificacao.py` e
  `test_whatsapp_pergunta.py` não mudaram (testam só a lógica de conversa, que é
  independente do provedor). Suíte inteira: 42/42 passando.
- Variáveis de ambiente novas (ver `.env.example`): `WHATSAPP_META_VERIFY_TOKEN`,
  `WHATSAPP_META_APP_SECRET`, `WHATSAPP_META_ACCESS_TOKEN`,
  `WHATSAPP_META_PHONE_NUMBER_ID`, `WHATSAPP_META_TEMPLATE_RESPOSTA` (opcional),
  `WHATSAPP_META_TEMPLATE_IDIOMA` (opcional), `WHATSAPP_META_API_VERSION` (opcional). As
  antigas `TWILIO_*`/`WHATSAPP_URL_PUBLICA` deixam de ser usadas.

### Infraestrutura já configurada (continua valendo)

- HTTPS habilitado no ALB do `media-dev` — certificado ACM para `dev.media.med.br`.
- DNS migrado do Registro.br para Cloudflare (Registro.br não permite CNAMEs customizados e redirect automático ao mesmo tempo).

### Pendência ativa (bloqueador atual)

O código da migração está pronto, mas **nenhuma credencial real da Meta existe ainda** —
o Silvan precisa (não pode ser feito por mim, política de segurança):

1. Criar um app Meta (tipo "Business") em developers.facebook.com, adicionar o produto WhatsApp.
2. Completar a verificação do Meta Business Manager (CNPJ etc.) e vincular o número de telefone dedicado.
3. Gerar o token de acesso permanente (System User) e anotar o Phone Number ID.
4. Pegar o App Secret do app e escolher um Verify Token.
5. Cadastrar a URL do webhook + Verify Token em WhatsApp Manager > Webhooks, assinando o campo `messages`.
6. Registrar e esperar aprovação do template de resposta (mesmo texto/variáveis do template antigo da Twilio).
7. Configurar as 4-7 variáveis de ambiente novas no Elastic Beanstalk (`media-dev`, depois `media-qa`/`media-prod`).

Ver checklist completo com links e detalhe de cada passo em `PLANO_WHATSAPP.md`.

### Próximos passos sugeridos

- Silvan completar o checklist de credenciais Meta acima.
- Depois de configurado: teste de ponta a ponta em `media-dev` (mandar mensagem real de
  um celular de teste, confirmar handshake do webhook, confirmar resposta automática).
- Repetir configuração de variáveis de ambiente para `media-qa` e `media-prod` quando for hora de promover essa fatia.
- Continuar a Fatia 6.
- Avaliar se vale criar um segundo Content Template com o menu embutido (3 variáveis) para reaprovação futura.

## Fatia 8 — PWA da equipe com notificação push (nova nesta sessão)

Enquanto o bloqueio do WhatsApp (acima) fica em aberto, o Silvan pediu uma forma alternativa de avisar a equipe sem depender do WhatsApp de volta: um **PWA (Progressive Web App)** que o médico instala no celular e recebe notificação push nativa do navegador quando chega uma pergunta nova de paciente — o paciente continua conversando 100% pelo WhatsApp normalmente, só a notificação do lado da equipe é que passou a ter esse canal extra.

### Decisões de escopo (confirmadas com o Silvan)

- Só para a equipe (médico), nunca para o paciente — o paciente não usa o PWA.
- Notificação push nativa do navegador (Web Push / VAPID), não um app nativo de loja de aplicativos.
- **Só médico recebe, nunca secretária/administrativo** — mesmo que ambos tenham vínculo ativo no mesmo Grupo.
- **Dentro dos médicos, só quem é responsável pelo exame daquela pergunta específica é avisado** — a mesma regra que já existia para decidir o que aparece na tela `/equipe/perguntas` de cada médico (`_restringir_perguntas_para_medico`): médico principal do exame (`Exame.medico_id`) + médicos extra (`Exame.medicos_extra`); para pergunta geral (sem exame vinculado), só médicos com a permissão `perm_pacientes`.

### O que foi implementado

- **`app/models.py`**: novo modelo `PushSubscription` (guarda a inscrição push de cada navegador/aparelho: `endpoint`, `p256dh`, `auth`, vinculado a um `usuario_id`).
- **`app/push_notificacoes.py`** (novo): módulo central — `notificar_equipe_nova_pergunta(pergunta)` calcula quem deve ser avisado (`_usuarios_para_notificar`, replicando a regra de `_restringir_perguntas_para_medico`) e envia a notificação via `pywebpush`. Chamado logo após criar uma `PerguntaPendente` nova em `app/routes_paciente.py` (chat do paciente) e `app/whatsapp_conversa.py` (pergunta feita pelo WhatsApp). Sem as variáveis VAPID configuradas, a função não faz nada (mesmo padrão de "falha aberta" já usado no envio de WhatsApp).
- **`app/static/manifest.json`** e **`app/static/sw.js`** (novos): manifesto do PWA (nome, ícones, tela inicial `/equipe/perguntas`) e o service worker (registra o push, mostra a notificação, abre a tela certa ao clicar). Ícones gerados em `app/static/img/pwa/`.
- **`app/routes_medico.py`**: 3 rotas novas (`/equipe/push/vapid-public-key`, `/equipe/push/subscribe`, `/equipe/push/unsubscribe`) para o navegador buscar a chave pública e registrar/remover a inscrição.
- **`app/templates/base.html`**: para usuários com `tipo == "medico"`, carrega o manifesto do PWA, registra o service worker e mostra um banner ("Ative as notificações para ser avisado no celular...") com botão para autorizar — nada disso aparece para secretária/administrativo.
- **`app/__init__.py`**: rotas `/sw.js` e `/manifest.json` na raiz (exigência técnica do padrão PWA) e leitura das 3 variáveis de ambiente VAPID.
- **`gerar_chaves_vapid.py`** (novo, raiz do repo): script para gerar o par de chaves VAPID (rodar só uma vez — gerar de novo invalida toda inscrição já feita pela equipe).
- **`migrar_banco.py`**: criação da tabela `push_subscriptions`.
- **`requirements.txt`**: `pywebpush` (mais `setuptools<71`, necessário para uma dependência dele instalar corretamente).

### Configuração feita em `media-dev`

3 variáveis de ambiente novas no Elastic Beanstalk, geradas pelo script acima e **já configuradas pelo Silvan** ("Chaves salvas"):
- `VAPID_PUBLIC_KEY`
- `VAPID_PRIVATE_KEY`
- `VAPID_CLAIM_EMAIL` (`mailto:contato@inflor.com.br`)

### Como instalar no celular (orientado ao Silvan)

- **Android/Chrome**: abrir o site, tocar em "Ativar notificações" no banner (ou usar o menu do navegador → "Adicionar à tela inicial" para instalar como app). Push funciona mesmo só pelo navegador, sem precisar instalar.
- **iPhone/Safari**: **precisa iOS 16.4 ou mais recente E o PWA precisa estar de fato instalado na tela de início** via Safari → botão Compartilhar → "Adicionar à Tela de Início". Só abrir pelo navegador (sem instalar) **não** ativa push no iOS — diferente do Android.

### Pendência ativa (bug reportado, NÃO resolvido)

O Silvan testou no iPhone (mandou uma pergunta de teste) e a notificação **não chegou**. Isso ficou sem diagnóstico — a conversa foi interrompida antes de conseguir confirmar com ele: (a) se o banner "Ativar notificações" foi tocado e a permissão foi de fato concedida; (b) a versão do iOS; (c) se o PWA estava genuinamente instalado na tela de início (não só aberto numa aba do Safari); (d) — possibilidade nova, depois do ajuste fino de escopo por exame — se a pergunta de teste era de um exame do qual aquele médico específico não é responsável, caso em que a notificação corretamente NÃO deveria disparar (esse ajuste de escopo foi implementado depois do teste do Silvan, então a ordem dos eventos importa para o diagnóstico). **Retomar esse diagnóstico é o próximo passo mais importante desta fatia.**

## Licença individual do médico + calendário de pagamento (nova nesta sessão)

> Nota de numeração: o código chama isso de "Fatia 8" nos comentários (`app/models.py`, `app/routes_auth.py`, `app/routes_medico.py`, `app/routes_dono.py`, `migrar_banco.py`, `seed.py`) — mesmo número já usado acima pelo PWA de notificação push. É só uma coincidência de numeração entre sessões diferentes (cada uma não via o trabalho da outra), **não é a mesma fatia** e não há conflito de código entre elas. Vale ajustar a numeração dos comentários numa limpeza futura, se incomodar.

O Silvan pediu que o médico tenha acesso a quando sua licença vai vencer, com um menu para isso inclusive no app mobile. Ao esclarecer o escopo, ele corrigiu uma suposição importante: **a cobrança é por médico, não por Grupo** (`Grupo.valor_por_medico × medicos_distintos` continua existindo, mas é só uma estimativa) — a licença vale a partir do momento do cadastro, independente de o médico estar ou não vinculado a um Grupo de trabalho.

### Licença individual (`Usuario.licenca_status` / `licenca_vencimento`)

- **`app/models.py`**: `Usuario` ganhou `licenca_status` (`trial`/`ativa`/`inadimplente`/`bloqueada`, mesmo vocabulário de `Grupo.status`) e `licenca_vencimento` (Date), mais o método `verificar_vencimento_licenca()` (mesma regra de `Grupo.verificar_vencimento_trial()` — trial vencido vira `inadimplente`, sem commit automático).
- **Só informativo por enquanto**: vencer a licença **não bloqueia** o acesso (decisão explícita do Silvan) — fica para uma iteração futura se for o caso.
- **`app/routes_auth.py`** (`cadastro()`) e **`app/routes_grupo.py`** (`convidar()`, ação "criar_conta"): todo médico novo já nasce com `licenca_vencimento` = hoje + `PlataformaConfig.trial_dias` (o mesmo parâmetro configurável que os Grupos usam para o trial deles) — não é uma constante de negócio nova.
- **`app/routes_medico.py`**: nova rota `/equipe/minha-licenca` (`minha_licenca()`), só para médico (secretária é redirecionada). Template `medico/minha_licenca.html` mostra status + vencimento.
- **`app/templates/base.html`**: item de menu "Minha licença" — **visível tanto no desktop quanto no celular** (sem `d-md-none` nem `oculto_no_celular_do_medico`), atendendo ao pedido explícito de acesso mobile.
- **`app/routes_dono.py`** / **`app/templates/dono/usuarios.html`**: nova coluna "Licença" na lista de usuários, com badge de status e um formulário rápido (status + data) para o dono editar a licença de cada médico. Rota: `POST /dono/usuarios/<id>/licenca`.

### Calendário de pagamento mensal (`LicencaPagamento`)

Pedido seguinte do Silvan: "criar um calendário de pagamento mensal" e mostrar na tela de licença se o médico pagou ou não. Esclarecido antes de implementar: controle **100% manual** do dono (não existe gateway de pagamento integrado), histórico dos últimos meses (não só o mês atual), e esse calendário **convive** com `licenca_status`/`licenca_vencimento` — não substitui.

- **`app/models.py`**: novo modelo `LicencaPagamento` (`usuario_id`, `mes` — sempre dia 1 do mês, `pago`, `pago_em`), com `UniqueConstraint(usuario_id, mes)`. Função `garantir_meses_licenca(usuario)` gera as linhas que faltam, como "não pago", desde o mês do cadastro do médico até o mês atual — chamada sempre que a tela é aberta (médico ou dono), ninguém precisa "abrir o mês" manualmente.
- **`medico/minha_licenca.html`**: passou a mostrar o histórico completo, mês a mês, com badge Pago/Não pago.
- **`app/routes_dono.py`**: `/dono/usuarios` mostra se o mês atual está pago ou não pago de cada médico; link "ver calendário" leva para `/dono/usuarios/<id>/licenca/pagamentos` (novo template `dono/usuario_licenca_pagamentos.html`), onde o dono marca cada mês como pago/não pago com um botão (`POST /dono/usuarios/<id>/licenca/pagamentos/<pagamento_id>/marcar`).
- **`migrar_banco.py`**: as colunas novas de `Usuario` (`licenca_status`/`licenca_vencimento`) precisaram de `ALTER TABLE`, com backfill (`licenca_status='ativa'` para médicos já existentes sem `licenca_vencimento`, já que essa migração deixaria de fazer sentido pra contas anteriores à fatia). A tabela `licenca_pagamentos` é nova e **não precisou de `ALTER TABLE`** — é criada sozinha pelo `db.create_all()` que já roda no topo do script (mesmo caso de `push_subscriptions`).
- **`seed.py`**: 3 médicos de demonstração cobrindo os três cenários (ativa/pago, trial prestes a vencer, inadimplente/não pago).

### Testes e commits

- `test_licenca_medico.py` (novo): 34 checagens cobrindo cadastro → trial automático, tela do médico, visibilidade no menu mobile, vencimento automático sem bloqueio, edição pelo dono, geração automática dos meses, marcação de pagamento e isolamento entre usuários (não deixa marcar pagamento de outro médico).
- Suíte completa rodada isolada (banco limpo por arquivo) depois de cada mudança — sem regressão em relação à baseline já existente (as falhas pré-existentes de outros arquivos `test_*.py` não têm relação com esta fatia, confirmado com `git stash` antes de começar).
- Dois commits locais em `dev` (ainda não passaram pelo push manual/automático do Silvan até a data deste documento): `577dd7c` (licença individual) e `817ed11` (calendário de pagamento), cada um com exatamente os arquivos daquela parte — nenhum dos outros arquivos com mudanças em andamento na pasta (WhatsApp, PWA, etc.) foi tocado ou incluído nesses commits.

### Fora do escopo desta fatia (perguntado ao Silvan, ainda sem decisão) — **todos os 3 itens abaixo já foram implementados em rodadas seguintes, ver seção "Extensões da licença individual" logo adiante**

- ~~Mostrar um **valor de cobrança por médico** na tela de licença (hoje só status/vencimento/pago-não pago, sem valores).~~
- ~~**Aviso automático para o dono** quando um médico ficar sem pagar por mais de N meses (hoje é só uma indicação visual passiva na lista/calendário, sem notificação nenhuma).~~
- ~~Gateway de pagamento real (cartão/PIX/boleto processado automaticamente) — decisão explícita do Silvan de manter 100% manual por enquanto.~~

## Extensões da licença individual (novas nesta sessão)

Depois do calendário de pagamento (seção anterior), o Silvan pediu para seguir com os 3 itens que tinham ficado "fora do escopo" — em rodadas separadas, cada uma com commit próprio.

### 1. Valor de cobrança por médico (`Usuario.valor_licenca_mensal`)

- **`app/models.py`**: `Usuario` ganhou `valor_licenca_mensal` (Numeric(10,2), opcional) — valor mensal **negociado individualmente com cada médico** (varia por médico, não é um valor único da plataforma).
- Editável só em **`/dono/usuarios`** (`POST /dono/usuarios/<id>/licenca`, mesmo formulário de status/vencimento) — decisão explícita do Silvan de **não** mostrar esse valor na tela do próprio médico nem guardar um valor por mês no calendário nessa rodada (isso só veio depois, ver item 3 abaixo).
- Aceita vírgula decimal (mesmo padrão de `Grupo.valor_por_medico`); deixar o campo em branco limpa para `None`.
- Commit: `8eb7721`.

### 2. Aviso automático de inadimplência (`Usuario.aviso_inadimplencia_meses`)

- Pedido: avisar o dono quando um médico acumula meses seguidos sem pagar. Ao esclarecer o escopo, o Silvan pediu explicitamente um **limite configurável por médico** ("eu configuro por médico"), não um número fixo pra plataforma toda — e só **destaque visual no painel**, sem e-mail.
- **`app/models.py`**: `Usuario.aviso_inadimplencia_meses` (Integer, NOT NULL, padrão 2 meses, editável por médico); `meses_consecutivos_sem_pagar(usuario)` conta quantos meses seguidos, a partir do mês atual pra trás, o médico está sem pagar (para no primeiro mês pago ou sem registro).
- **`/dono/usuarios`**: banner vermelho no topo listando quem passou do próprio limite, linha destacada (`table-danger`) e badge "X mês(es) seguido(s) sem pagar" ao lado do badge de mês atual pago/não pago; o próprio limite é editável no mesmo formulário inline de cada médico.
- Commit: `895c0bc`.

### 3. Valor por mês no calendário + valor na tela do médico + gateway Mercado Pago

Pedido seguinte do Silvan, junto com os itens 1 e 2 revisitados: mostrar o valor também na tela do próprio médico, guardar o valor cobrado em cada mês do calendário (não só na tela do dono), e — o maior dos três — integrar um gateway de pagamento real. Provedor escolhido pelo Silvan: **Mercado Pago**, com escopo de **cobrança automática com webhook** (confirmação de pagamento sem o dono precisar marcar manualmente).

- **Valor na tela do médico**: `medico/minha_licenca.html` passou a mostrar `current_user.valor_licenca_mensal` junto com status/vencimento (sem mudança de rota — `current_user` já está disponível no template).
- **Valor por mês (`LicencaPagamento.valor`)**: nova coluna Numeric(10,2), uma **fotografia** do valor do médico no momento em que o mês nasce (`garantir_meses_licenca`) — não muda retroativamente se o valor do médico mudar depois (é como uma fatura já emitida). Aparece tanto no calendário do dono (`dono/usuario_licenca_pagamentos.html`) quanto no do médico (`medico/minha_licenca.html`).
- **Gateway Mercado Pago (`app/mercadopago_integration.py`, novo módulo)**:
  - `criar_preferencia_pagamento(pagamento)`: cria uma preferência de pagamento (Checkout Pro) pra UM mês específico, gravando `mp_preference_id`/`mp_status`/`mp_init_point` no `LicencaPagamento` e travando o `valor` cobrado nessa preferência.
  - `_assinatura_valida(data_id, request_id)` + `consultar_pagamento(payment_id)`: validação da assinatura do webhook (cabeçalho `X-Signature`, HMAC-SHA256 sobre um "manifest" `id:...;request-id:...;ts:...;`, conforme documentação oficial do Mercado Pago) e confirmação do pagamento **direto na API** antes de marcar qualquer mês como pago (nunca confia só no conteúdo da notificação recebida).
  - Nova rota **pública** `POST /webhooks/mercadopago` (`app/routes_pagamentos_webhook.py`, blueprint próprio) — recebe a notificação, valida a assinatura (falha fechada: sem `MERCADOPAGO_WEBHOOK_SECRET` configurado, recusa tudo — mesmo princípio do webhook de WhatsApp em `app/routes_whatsapp.py`), e sempre responde 200 (mesmo quando recusa) pra não fazer o Mercado Pago reentregar a notificação.
  - Nova rota `POST /dono/usuarios/<id>/licenca/pagamentos/<pagamento_id>/cobrar` — o dono gera (ou regenera) a cobrança real de um mês específico; o link fica visível tanto pro dono (`dono/usuario_licenca_pagamentos.html`) quanto pro médico ("Pagar agora" em `medico/minha_licenca.html`).
  - **Isto é uma camada ADITIVA** — o controle manual (`usuario_licenca_pagamento_marcar`) continua existindo do lado do dono, útil pra Pix fora do sistema ou acordos informais (decisão do Silvan de manter os dois caminhos, não substituir um pelo outro).
  - **Configuração necessária** (variáveis de ambiente, documentadas em `.env.example`, nunca em código): `MERCADOPAGO_ACCESS_TOKEN` (comece pelas credenciais de TESTE) e `MERCADOPAGO_WEBHOOK_SECRET` (gerado em Suas integrações > Webhooks > Configurar notificações). **Sem essas variáveis configuradas em produção, o botão "Gerar cobrança" falha com uma mensagem clara** — nada quebra, mas nenhuma cobrança real é gerada até o Silvan cadastrar as credenciais.
  - **Testado só com chamadas de API simuladas** (monkeypatch de `requests.post`/`requests.get`, sem nenhuma chamada de rede de verdade) — o fluxo de ponta a ponta com o Mercado Pago de verdade (credenciais de teste, webhook configurado apontando pra `media-dev`) ainda precisa ser validado manualmente pelo Silvan antes de confiar no gateway em produção.
- Migração: `migrar_banco.py` ganhou `ALTER TABLE licenca_pagamentos ADD COLUMN` para `valor`, `mp_preference_id`, `mp_payment_id`, `mp_status`, `mp_init_point`.
- Testes: novo arquivo `test_licenca_pagamento_valor_e_gateway.py` (26 checagens) — valor na tela do médico, fotografia do valor por mês (incluindo não mudar retroativamente), geração de cobrança sem credenciais (mensagem de erro) e com credenciais (preferência simulada), link "Pagar agora" na tela do médico, webhook com assinatura válida (marca como pago) e inválida (recusa, sem processar), e webhook sem secret configurado (falha fechada).
- Commit: pendente ao final desta rodada (ver `git log` em `dev`).

## Otimização de custo — importação de PDF de preparo

O Silvan notou que importar um PDF para virar modelo de preparo estava consumindo muitos tokens de IA, e perguntou se importar uma imagem PNG em vez de PDF seria mais leve. A causa raiz real (diferente da hipótese inicial) é que a Claude processa cada página de um PDF nativo de forma parecida com uma imagem por baixo dos panos — PNG teria custo igual ou pior, não menor.

**Correção implementada (1ª rodada)** em `app/ia_pdf_preparo.py`: antes de mandar o PDF inteiro pra IA, o sistema passou a tentar extrair o texto puro do PDF de graça (reaproveitando `app.pdf_preparo.extrair_texto`, que já existia) e manda **só o texto** para a IA — bem mais barato. O PDF nativo (caminho caro) só é usado como fallback quando o texto extraído vier vazio ou quase vazio (sinal de PDF escaneado/imagem, sem texto selecionável).

**Troca de motor de IA (2ª rodada, mesma sessão)**: mesmo com a otimização acima, o Silvan achou o custo ainda alto (~US$0,10 por extração) e pediu para trocar de provedor. `app/ia_pdf_preparo.py` foi reescrito para usar **Google Gemini** (`gemini-2.5-flash`, pacote `google-genai`) em vez da Claude/Anthropic — só nessa tarefa de extração de PDF, mantendo a mesma estratégia de custo (texto primeiro, PDF nativo só como fallback). **O chat de dúvidas do paciente (`app/ia_preparo.py`) continua na Claude/ChatGPT sem nenhuma mudança** — são módulos independentes, decisão explícita do Silvan de não migrar essa parte (o reconhecimento de marca comercial de medicamento que o chat depende funciona melhor na Claude).

- Nova variável de ambiente: `GEMINI_API_KEY` (chave gerada em aistudio.google.com/apikey, projeto "Default Gemini Project" do Silvan) — **já configurada por ele no `media-dev`**. Opcionalmente `GEMINI_MODEL` para trocar o modelo (padrão `gemini-2.5-flash`). Sem a chave, cai na extração heurística por regex (`app.pdf_preparo`), nada quebra.
- `requirements.txt` ganhou `google-genai>=1.0`.
- Atenção ao nível de faturamento da chave do Silvan (aparecia como "Pagamento do Firebase, Nível 1 · Pré-pagamento") — contas gratuitas do Gemini têm limite de taxa baixo; vale confirmar se o faturamento está mesmo ativo se o volume de importação de PDF crescer.

### Bug encontrado e corrigido: 502 Bad Gateway ao importar PDF grande

Logo depois da troca para o Gemini, o Silvan tentou importar um PDF real (baixado da internet) e a aplicação inteira caiu com **502 Bad Gateway** em `media-dev` — não só a rota de importar PDF, o site inteiro parou de responder por alguns minutos.

**Diagnóstico** (via logs do Elastic Beanstalk, `eb-engine.log` e `web.stdout.log`/nginx `error.log`): a extração via Gemini funcionou normalmente. O erro real foi `nginx: upstream sent too big header while reading response header from upstream`, precedido por um aviso do Flask: `The 'session' cookie is too large (...) The final size was 4408 bytes but the limit is 4093 bytes`. Causa raiz: a rota de importação (`app/routes_medico.py:preparo_modelos_importar_xlsx`) guardava a sugestão extraída inteira (incluindo todo o texto de "instruções") em `session["preparo_sugestao_importada"]` — um cookie assinado pelo Flask — para sobreviver a um redirect até a tela de revisão. Isso já existia antes da troca de IA, mas o texto extraído desse PDF específico (mais longo que os testados antes) estourou o limite de 4KB por cookie, e o nginx recusa qualquer resposta cujo cabeçalho (incluindo o `Set-Cookie`) passe do limite dele — daí o 502 na aplicação inteira, não um erro amigável.

**Correção**: a rota agora renderiza a tela de revisão (`medico/preparo_modelo_form.html`) **diretamente na resposta do próprio upload do PDF**, em vez de guardar a sugestão na sessão e redirecionar — elimina a dependência do cookie para esse caminho, então PDFs longos não têm mais esse limite. (Os outros dois pontos que usam a mesma sessão — importação de Excel com uma aba, e escolha de aba quando há várias — não foram alterados, pois planilhas tendem a gerar sugestões bem menores; se algum dia um Excel muito grande também estourar o cookie, aplicar a mesma correção lá.)

Suíte de testes completa (43 arquivos) rodada de novo depois de cada mudança desta seção — sem regressão.

## 5ª rodada (2026-09-10) — migração para Render, fix crítico de "Apagar dados", templates WhatsApp aprovados, ajustes de cadastro/menu

### Migração de infraestrutura: Elastic Beanstalk → Render

O `media-dev` deixou de rodar no AWS Elastic Beanstalk e passou a rodar no **Render**
(decisão do Silvan, 2026-09-04) — plano Free, serviço `media-dev` + banco Postgres
`media-dev-db`, ambos descritos em `render.yaml` na raiz do repo. Push em `dev` continua
disparando deploy automático, agora direto pelo Render (`autoDeploy: true`), sem passar
mais pelo GitHub Actions para este ambiente.

- **`startCommand`** (substitui o hook `.platform/hooks/predeploy/01_migrar_banco.sh` do
  Elastic Beanstalk): `python gerar_deploy_info_render.py; python migrar_banco.py &&
  gunicorn application:application --timeout 120`. Migração de schema continua em
  `migrar_banco.py` (inalterado, mesma disciplina de `ALTER TABLE ... ADD COLUMN IF NOT
  EXISTS`), só passou a rodar encadeado no `startCommand` porque o plano Free do Render
  não suporta `preDeployCommand`.
- **`gerar_deploy_info_render.py`** (novo): como o GitHub Actions não roda mais para a
  branch `dev`, esse script tampa o buraco gerando `deploy_info.json` localmente no
  próprio Render (usa `git rev-parse`/`git log` no checkout, que o build do Render
  mantém) — é isso que alimenta o "versão X (HEAD) · último deploy" na tela de login e o
  histórico de versões (tabela `HistoricoDeploy`, ver `_registrar_deploy_atual` em
  `app/__init__.py`).
- **Variáveis de ambiente**: mesma lista de sempre (`ANTHROPIC_API_KEY`, `GEMINI_API_KEY`,
  `OPENAI_API_KEY`, `WHATSAPP_META_*`, `MERCADOPAGO_*`, `VAPID_*`), agora configuradas em
  Render → media-dev → Environment (em vez do console do Elastic Beanstalk).
- **Plano Free do Render — limitações relevantes para depuração futura**: sem Shell (pede
  upgrade para o plano Starter), sem Zero Downtime, sem Persistent Disks, a instância
  "dorme" após inatividade (aviso "Your free instance will spin down..." visível no
  dashboard).
- **Armadilha descoberta nesta rodada, guardar para o futuro**: depois de um deploy do
  commit certo aparecer como "Deploy succeeded | Live" no Render (log confirmando
  `deploy_info.json gerado: commit <hash certo>` e "Your service is live"), o site em
  produção continuou servindo o código de um commit ANTERIOR por um bom tempo — mesmo
  testado em aba anônima, com `?cache-bust` na URL, e depois de descartar hipóteses de
  serviço duplicado, domínio customizado extra, múltiplas instâncias e processo travado
  (todas checadas e descartadas nas Settings/Events do Render). **A causa foi o build
  cache do Render ficando obsoleto entre deploys consecutivos** — resolvido fazendo um
  **Manual Deploy → limpar o cache de build** pelo dashboard. Se isso voltar a acontecer
  (deploy "Live" no Render mas comportamento/versão antigos no site), esse é o primeiro
  atalho a tentar, antes de qualquer investigação mais profunda.

### Fix crítico: "Apagar todos os dados" quebrava com FK violation no Postgres

A função de wipe-all-data (`app/limpar_dados.py`, usada pelo dono para zerar a conta)
apagava `PreparoModelo` (e tabelas dependentes: `PreparoCorte`, `PreparoInfoGeral`,
`PreparoAlimento`, `PreparoExameAnterior`, `PreparoMedicamentoSuspenso`,
`PreparoMedicamentoMantido`) **antes** de apagar `Exame` — só que `Exame.preparo_modelo_id`
é uma FK para `preparo_modelos.id`, então em Postgres real (não em SQLite, usado nos
testes locais) isso sempre lançava `ForeignKeyViolation`, quebrando a função no primeiro
uso em produção. Corrigido invertendo a ordem: `Exame` (e a tabela de associação
`exame_medicos_associados`) agora é apagado **antes** dos `PreparoModelo`/tabelas
dependentes. Validado contra um Postgres 16 local de teste (não só SQLite) antes de
confiar na correção — reproduzir bugs de FK exige testar no mesmo motor de banco da
produção, SQLite é frouxo demais com integridade referencial para pegar isso sozinho.
Commit: `df11641`. Confirmado funcionando em produção pelo Silvan.

### WhatsApp: 3 templates Meta aprovados/em aprovação + ajuste de variável vazia

Continuação da Fatia 7 (seção acima) — as credenciais Meta já estavam configuradas desde
a 4ª rodada; nesta rodada o Silvan efetivamente criou e submeteu os templates que
faltavam em WhatsApp Manager:

- `boas_vindas_clinica` (2 variáveis) — mensagem de boas-vindas ao paciente/médico
  recém-cadastrado.
- `preparo_cadastrado_medico` (1 variável) — aviso ao médico de que já pode testar a IA,
  depois de cadastrar um modelo de preparo.
- `resposta_duvida_paciente` (2 variáveis, **novo nesta rodada**) — resposta a uma
  pergunta do paciente quando a janela de 24h já fechou (variável
  `WHATSAPP_META_TEMPLATE_RESPOSTA` já existia desde a migração para Meta direta, mas o
  template em si só foi criado agora).

Todos passaram por reclassificação automática da Meta de "Utilidade" para "Marketing"
(aceito, a pedido do Silvan, em vez de tentar reescrever para forçar "Utilidade") e pela
regra de que uma variável de template não pode ficar no início/fim do corpo da mensagem
(contornado reescrevendo o texto para sempre ter conteúdo fixo depois da última
variável). As 3 variáveis de ambiente correspondentes
(`WHATSAPP_META_TEMPLATE_BOAS_VINDAS`, `WHATSAPP_META_TEMPLATE_MEDICO_PREPARO_CADASTRADO`,
`WHATSAPP_META_TEMPLATE_RESPOSTA`) foram configuradas no Render.

Ajuste de código relacionado: `enviar_boas_vindas_whatsapp` (`app/whatsapp_envio.py`)
passou a mandar `aviso_extra.strip() or " "` em vez de string vazia — a Graph API da Meta
rejeita variável de template vazia, então quando não há aviso extra manda um espaço em
branco só para satisfazer a API.

Pendência: os 3 templates estavam "Em análise" na Meta ao final desta rodada — falta
confirmar aprovação e testar de ponta a ponta (mensagem de boas-vindas chegando de fato
no WhatsApp de um cadastro novo).

### Cadastro público: campos obrigatórios + confirmação de senha + menu "Meus dados"

Pedido do Silvan, com este escopo confirmado por ele (só se aplica a cadastros NOVOS, sem
checagem retroativa em contas existentes):

- **Todo o formulário de cadastro** (`app/routes_auth.py:cadastro()`,
  `app/templates/auth/cadastro.html`) virou obrigatório, **exceto Complemento** — antes só
  nome/e-mail/senha/CPF eram exigidos de verdade; telefone e CEP só validavam formato
  quando preenchidos (podiam ficar em branco); o resto do endereço (rua, número, bairro,
  cidade, UF) não tinha validação nenhuma (campos inclusive ficavam `readonly`,
  preenchidos só via ViaCEP).
- **Confirmação de senha** (campo `senha_confirmacao`, digitar duas vezes) — só na tela de
  cadastro inicial, não nas demais telas de senha (ex.: `trocar_senha`), a pedido
  explícito do Silvan.
- **Novo item de menu "Meus dados"** na barra lateral (`app/templates/base.html`) — leva
  para a tela `auth.meus_dados` que já existia (antes só acessível pelo menu de usuário no
  canto superior direito), permitindo ao médico/secretária ver e editar os próprios dados
  (ex.: telefone, se trocou de número) sem precisar abrir aquele menu secundário.
- 6 arquivos de teste (`test_medico_independente.py`, `test_licenca_medico.py`,
  `test_licenca_pagamento_valor_e_gateway.py`, `test_painel_agenda_do_medico.py`,
  `test_smoke.py`, `test_smoke_final.py`) tiveram os `POST /cadastro` atualizados para
  incluir os novos campos obrigatórios.

### Reorganização do menu lateral + máscaras em "Meus dados"

Pedido seguinte do Silvan, com uma ordem específica definida por ele (ver planilha que
ele compartilhou): **Painel, Meus dados, Exames & preparo, Pacientes, Meus exames
agendados, Médico + IA, Grupos de trabalho, Minha licença** — o item **"Primeiros
passos" saiu do menu** (a rota `medico.primeiros_passos` continua existindo, só sem link
fixo na barra lateral).

Além disso, na tela "Meus dados" (`app/templates/auth/meus_dados.html`), o telefone (e
também CPF, data de nascimento e CEP, que tinham o mesmo problema) apareciam **sem
formatação** na primeira abertura da tela — a máscara (`aplicarMascaraFixa`) só entrava
em ação a partir do próximo caractere digitado pelo usuário, não no valor já carregado do
banco. Corrigido para formatar o valor assim que a página abre.

### Paciente de teste do WhatsApp, visível (só) na tela "Meus pacientes"

Descoberta desta rodada: quando um médico se cadastra com telefone preenchido, o sistema
já cria automaticamente um `Paciente` sintético com `eh_teste=True` (usa o próprio
CPF/telefone/data de nascimento do médico) — usado como âncora técnica da tela "Testar IA
nos meus preparos" (ver `_paciente_teste_do_medico` em `app/routes_medico.py`). Esse
cadastro é **de propósito** excluído de toda lista/contagem/relatório de paciente real
(`_filtro_pacientes_da_empresa()`, comentário explícito no código: "não deve aparecer em
NENHUMA lista, contagem ou relatório de paciente de verdade") — por isso a tela "Meus
pacientes" aparecia vazia mesmo o médico já tendo se cadastrado, o que gerou uma dúvida do
Silvan sobre se o cadastro automático realmente existia.

Depois de confirmar com ele o escopo exato, a solução implementada foi cirúrgica: o
paciente de teste passou a aparecer **só na tela "Meus pacientes"** (`pacientes_lista()`
em `app/routes_medico.py` + `app/templates/medico/pacientes_lista.html`), numa linha
visualmente destacada com badges "Teste" / "Paciente de teste (Testar IA)", sem link de
"Detalhes" (a rota `pacientes_detalhe` também usa `_filtro_pacientes_da_empresa()` e daria
404 para esse cadastro) — **sem** alterar `_filtro_pacientes_da_empresa()` em si, então
contagens, relatórios e as demais listas continuam exatamente como antes, sem o paciente
de teste contaminando métrica nenhuma.

### Observação sobre o ambiente de trabalho desta rodada

Durante toda esta 5ª rodada, a ferramenta de terminal remoto (`device_bash`) esteve
indisponível ("no Plan9 drive shares mounted") para as pastas conectadas
(`media--src`, `oseupreparo--src`) — todo código foi entregue por cópia de arquivo
(`device_commit_files`) direto na pasta `C:\app\media\src`, nunca por comando git direto
na máquina do Silvan. Isso significa que **eu nunca rodo `git add`/`commit`/`push`
sozinho** — cabe sempre ao Silvan (manualmente no PowerShell, ou via o serviço Windows de
auto-commit/push mencionado na seção "Contexto do projeto" acima) revisar com `git diff`
e commitar o que foi entregue. Em pelo menos duas ocasiões desta rodada, uma primeira
tentativa de `device_commit_files` reportou sucesso mas o arquivo não apareceu de fato no
`git diff` do Silvan — resolvido re-enviando com a opção de forçar sobrescrita; vale
tentar isso primeiro se um arquivo "entregue" não aparecer no `git status` da máquina
dele.

**Atenção para a próxima sessão**: ao rodar `git status`/`git add` depois desta rodada, a
pasta local pode conter outras modificações não relacionadas ao que está documentado aqui
(por exemplo, em `app/models.py`, `app/routes_dono.py`,
`app/templates/dono/dashboard.html`, `render.yaml`, `migrar_banco.py`) — não foram feitas
nesta rodada, possivelmente sobras do serviço de auto-commit ou de trabalho anterior
ainda não commitado. Antes de comitar em bloco, confirmar com o Silvan o que cada arquivo
extra contém.

### Mudança de arquitetura (mesma rodada, depois da entrega acima): o médico agora TAMBÉM é um paciente real

Pergunta do Silvan que motivou isso: "Tomando como base que agora o médico se torna uma
paciente também, eu poderia realizar um agendamento de uma consulta para o paciente
médico para fins de testes?" — resposta original era não, porque o Paciente sintético
criado no cadastro do médico (`_paciente_teste_do_medico`, ver seção acima) tinha
`eh_teste=True` e era excluído de propósito de **toda** lista/contagem/relatório/agenda
via `_filtro_pacientes_da_empresa()`, então nem aparecia como opção para agendar.

**Decisão do Silvan, com o alcance todo confirmado explicitamente antes de implementar**:
em vez de só destravar o agendamento, ele preferiu simplificar o conceito por completo —
o Paciente criado no cadastro do médico **deixou de ser "de teste"** e passou a ser um
**paciente real desde a criação**, com o nome/CPF de verdade do médico (antes usava
`"Paciente de teste (uso interno de <nome>)"` e, sem CPF, um sintético
`TESTE-IA-<id>`). Consequência aceita conscientemente pelo Silvan: esse paciente-médico
agora aparece na agenda de qualquer secretária/médico da própria clínica, conta em
relatórios de volume/faturamento, e pode ser importado por outra clínica pelo CPF dele —
exatamente como qualquer outro paciente.

**O que mudou, por arquivo:**
- `app/models.py`: nada removido (a coluna `Paciente.eh_teste` continua existindo no
  banco por compatibilidade com dados históricos), mas ninguém mais grava `True` nela.
- `app/routes_medico.py`:
  - `_filtro_pacientes_da_empresa()` não exclui mais `eh_teste=True` — é esse filtro
    central, usado em quase toda tela de paciente/relatório, que agora inclui o
    paciente-médico automaticamente em tudo.
  - `_paciente_teste_do_medico()` (nome da função mantido por não valer a pena renomear
    tudo) foi **reescrita** — usa o CPF real do médico como identidade (com um CPF
    temporário sintético `SEM-CPF-<usuario.id>` só para médicos cadastrados antes do CPF
    virar obrigatório, até eles completarem o cadastro). Nova classe de exceção
    `PacienteMedicoConflitanteError`: se o CPF do médico já pertencer a OUTRO paciente
    (outro `cadastrado_por_id`), a função **recusa** criar/atualizar em vez de tentar
    resolver sozinha — decisão deliberada de segurança, ver próximo parágrafo.
  - `pacientes_lista()` não busca mais o paciente-médico à parte — ele já vem incluído
    normalmente na lista principal.
- `app/routes_auth.py` (`cadastro()`): captura `PacienteMedicoConflitanteError` em
  silêncio (não bloqueia a criação da CONTA do médico, que já foi commitada antes desse
  ponto) — só pula a criação do paciente-espelho e a mensagem de boas-vindas nesse caso
  raro.
- `app/templates/medico/pacientes_lista.html`: removido o bloco visual que mostrava o
  paciente-de-teste separado com badge "Teste" (implementado horas antes, na mesma
  rodada) — ficou obsoleto, já que ele agora está na lista normal com botão "Detalhes"
  funcionando (antes dava 404 de propósito).
- `test_testar_ia_smoke.py`: os dois asserts que checavam `eh_teste=True` e "não aparece
  na lista normal" foram invertidos para checar o oposto (paciente real, aparece
  normalmente).

**Por que a trava manual (`PacienteMedicoConflitanteError`) em vez de resolver sozinho**:
o mecanismo ANTIGO (documentado na seção "5ª rodada" acima, antes desta revisão) sabia
que podia sobrescrever o CPF de um "órfão" de recadastro porque ele era descartável
(`eh_teste=True`, sem histórico que importasse). Isso deixou de ser seguro: o
paciente-médico agora pode ter agendamentos e mensagens reais associados. Se um médico
recadastrar a própria conta (apagar e criar de novo) e o CPF colidir com o
paciente-espelho do cadastro anterior (ou com qualquer outro paciente real), o sistema
agora **recusa** e não mexe em nada sozinho — cabe a alguém (Silvan/dono) investigar
manualmente esse CPF duplicado. Isso ainda não foi testado em um cenário de recadastro
de verdade nesta rodada — vale ficar de olho se acontecer em produção.

**Achado à parte, não corrigido nesta rodada** (registrado para investigação futura): o
`Agendamento` sintético que `_garantir_agendamento_teste()` cria/atualiza para a tela
"Testar IA" usa `data_hora=agora` (não nulo) e não tem qualquer filtro que o esconda de
`Agendamento.query` — ele já podia estar aparecendo na lista de "próximos agendamentos"
e na contagem do dashboard do médico mesmo ANTES desta mudança de arquitetura (esse
comportamento é independente do que foi decidido aqui, é mais uma consequência de como
"Testar IA" sempre funcionou). Vale confirmar visualmente em produção e decidir se isso é
aceitável ou se esse agendamento-âncora deveria ganhar algum sinalizador.

Testes rodados depois desta mudança (banco limpo + seed por arquivo, mesma disciplina de
sempre): `test_testar_ia_smoke.py` (reescrito), `test_medico_independente.py`,
`test_licenca_medico.py`, `test_painel_agenda_do_medico.py`, `test_meus_dados.py`,
`test_conta_unica_paciente.py`, `test_grupo_agendamento.py`, `test_paciente_da_empresa.py`,
`test_cadastro_global_importar_cpf.py`, `test_status_lista_pacientes.py`,
`test_reverter_status_cadastro_paciente.py`, `test_dono_conteudo_clinico.py` — todos
passando. `test_smoke.py` continua com a mesma falha pré-existente já documentada em
rodadas anteriores (`colonoscopia_id = colonoscopia.id`, linha ~1298), confirmada
independente desta mudança rodando com e sem o código novo (`git stash`). Também validado
manualmente (script ad-hoc, depois apagado) que um médico cadastrado com CPF consegue de
fato ter uma consulta agendada de verdade via `medico.agenda_novo` (POST) usando o
próprio cadastro de paciente — o pedido original do Silvan nesta rodada.

### Novo aviso de WhatsApp: paciente é avisado quando um agendamento é criado (mesma rodada)

Pedido do Silvan (2026-09-10, mesmo dia): quando um agendamento REAL é criado para um
paciente, ele deve receber um aviso pelo WhatsApp com a data/hora do exame, e ser
lembrado de que aquele número é o canal para tirar dúvidas sobre o preparo.

**Implementado**:
- Nova função `enviar_agendamento_criado_whatsapp(agendamento)` em
  `app/whatsapp_envio.py`, seguindo exatamente o mesmo padrão das outras (fail-open,
  usa `paciente.telefone`, template Meta próprio via nova variável de ambiente
  `WHATSAPP_META_TEMPLATE_AGENDAMENTO_CRIADO`, COM TRÊS variáveis: `{{1}}` nome do
  paciente, `{{2}}` nome do exame, `{{3}}` data/hora formatada
  (`dd/mm/aaaa às HH:MM`)).
- Texto sugerido do corpo do template (aprovado pelo Silvan nesta rodada, "curto e
  direto"): *"Olá {{1}}, tudo bem? Seu exame {{2}} foi agendado para {{3}}. Salve este
  número: é por aqui que você tira dúvidas sobre o preparo do exame."* — respeita a
  regra da Meta de não iniciar/terminar o corpo com uma variável. **Este template
  ainda não existe no WhatsApp Manager** — precisa ser criado e submetido para
  aprovação pelo Silvan, como os 3 anteriores (`boas_vindas_clinica`,
  `preparo_cadastrado_medico`, `resposta_duvida_paciente`), categoria "Marketing",
  idioma `pt_BR`.
- Chamada inserida em `app/routes_medico.py`, dentro de `medico.agenda_novo` (POST),
  logo após o `db.session.commit()` que cria o `Agendamento` — **confirmado por
  investigação nesta rodada que esse é o ÚNICO lugar do sistema onde um agendamento
  REAL é criado** (o grep por `Agendamento(` em `app/routes_grupo.py` não encontrou
  nenhuma criação lá, só um comentário; agendamento por Grupo passa pela mesma rota
  `medico.agenda_novo`, só varia a filial). Dispara **só na criação inicial** — não
  há hoje uma rota de edição/reagendamento que precisasse do mesmo aviso (decisão do
  Silvan: só criação, por enquanto).
- **Importante, para não confundir com o achado do parágrafo anterior**: este aviso
  NÃO é (e não deve ser) disparado para o agendamento sintético que
  `_garantir_agendamento_teste()` cria para a tela "Testar IA" — só o agendamento
  real feito por `medico.agenda_novo` chama `enviar_agendamento_criado_whatsapp`.
  Testado explicitamente (script ad-hoc com mock, depois apagado): a chamada acontece
  exatamente uma vez ao criar um agendamento real via POST, e zero vezes ao usar
  "Testar IA".

**Pendências para o Silvan**:
1. Criar o template `WHATSAPP_META_TEMPLATE_AGENDAMENTO_CRIADO` no WhatsApp Manager
   (nome sugerido: `agendamento_criado`) com o corpo de 3 variáveis acima, submeter
   para aprovação da Meta.
2. Depois de aprovado, configurar a variável de ambiente
   `WHATSAPP_META_TEMPLATE_AGENDAMENTO_CRIADO` em `media-dev` (Render → Environment)
   com o nome exato do template aprovado — sem essa variável configurada, o envio é
   só pulado (mesmo padrão de falha aberta de sempre), o agendamento em si nunca
   quebra por causa disso.
3. Validar em produção, depois de configurado, que a mensagem chega corretamente ao
   criar um agendamento de verdade.

Testes rodados depois desta mudança (banco limpo + seed): `test_testar_ia_smoke.py`
(sem alterações necessárias, continua passando) e um script ad-hoc
(`test_whatsapp_agendamento_criado.py`, criado e apagado nesta rodada) que usa
`unittest.mock.patch` para confirmar a chamada e seus parâmetros sem depender de
credenciais reais da Meta — todos passando. `test_smoke.py` continua com a mesma
falha pré-existente já documentada (`colonoscopia_id`, linha ~1298), não relacionada
a esta mudança.

### Atalho "Agendar exame" no menu lateral (mesma rodada)

Pedido do Silvan (2026-09-10, mesmo dia, com print do menu): faltava um jeito direto
de chegar em "Novo agendamento" pelo menu — antes só se chegava lá pelo botão dentro
do Painel ("agenda completa"). Adicionado item **"Agendar exame"** (ícone
`bi-calendar-plus`) em `app/templates/base.html`, logo abaixo de "Pacientes" e acima
de "Meus exames agendados" — aponta para a rota já existente `medico.agenda_novo`
(a mesma que ganhou o aviso de WhatsApp acima), sem nenhuma mudança de backend.
Segue o mesmo padrão dos outros itens (fica oculto no menu reduzido do celular do
médico, `oculto_no_celular_do_medico`, igual a "Pacientes" e "Exames & preparo").
Confirmado manualmente que o link aparece e aponta pra URL certa.

### "Meus dados", "Pacientes" e "Agendar exame" também no menu reduzido do celular (mesma rodada)

Pedido do Silvan (2026-09-10, mesmo dia): esses 3 itens também precisavam aparecer no
"portal do médico" — esclarecido via pergunta ao Silvan que isso significa o **menu
reduzido do celular do médico** (não a tela `portal/atendimento.html` em si), que hoje
só tinha "Portal de atendimento", "Testar IA nos meus preparos" e "Minha licença"
fixos (o resto do menu completo fica escondido nesse tamanho de tela via a classe
`oculto_no_celular_do_medico`, ver `app/templates/base.html`).

Adicionadas 3 cópias mobile (`d-md-none`) em `app/templates/base.html`, logo antes do
link mobile de "Portal de atendimento" já existente — mesmo padrão já usado ali:
- "Meus dados" (ícone `bi-person-circle`) → `auth.meus_dados`
- "Pacientes" (ícone `bi-journal-plus`) → `medico.pacientes_lista`
- "Agendar exame" (ícone `bi-calendar-plus`) → `medico.agenda_novo` (o mesmo item
  novo do menu completo, ver seção anterior)

Nenhuma mudança de backend/rota — só navegação. Confirmado manualmente (requisição
HTTP direta, sem abrir de fato num celular) que os 3 links aparecem duplicados no
HTML (uma cópia "completa" oculta em telas grandes, uma cópia mobile), o que é o
comportamento esperado desse padrão de menu.

### "Exames & preparo" no celular do médico leva a um aviso, não à tela real (mesma rodada)

Pedido do Silvan (2026-09-10, mesmo dia): "Exames & preparo" também devia aparecer no
menu reduzido do celular do médico, mas essa configuração é "mais delicada" - o
Silvan prefere que só seja feita pela versão web (computador), porque se o médico for
testar o sistema pelo celular ele poderia se perder tentando editar um preparo ali.

**Implementado**:
- Nova rota `medico.preparo_modelos_aviso_mobile`
  (`GET /equipe/preparo-modelos/aviso-mobile`, mesmos decoradores
  `@login_required @staff_required` do resto do arquivo) em
  `app/routes_medico.py`, logo antes de `medico.preparo_modelos_lista` - só
  renderiza um aviso, não bloqueia nem redireciona a rota real (que continua
  acessível normalmente pelo computador, e por link direto se precisar).
- Novo template `app/templates/medico/preparo_modelos_aviso_mobile.html`: um
  `alert alert-warning` com o texto *"A configuração de exames e preparos é mais
  delicada e só pode ser feita pela versão web (computador) do MedIA. Acesse pelo
  navegador do computador para cadastrar ou editar um preparo."* e um botão
  "Voltar ao Painel".
- Em `app/templates/base.html`, o item mobile (`d-md-none`) de "Exames & preparo"
  no menu reduzido do celular aponta para este NOVO aviso
  (`medico.preparo_modelos_aviso_mobile`), diferente do item "completo" (visível em
  tablet/desktop, oculto no celular via `oculto_no_celular_do_medico`), que continua
  apontando direto para `medico.preparo_modelos_lista` (a tela real).

Confirmado manualmente (requisição HTTP direta): a rota de aviso responde 200 com a
mensagem e o botão de volta, e os dois links de "Exames & preparo" no HTML apontam
para URLs diferentes (`/equipe/preparo-modelos` no item desktop,
`/equipe/preparo-modelos/aviso-mobile` no item mobile), como esperado.

### Licença anual, como alternativa à mensal (mesma rodada)

Pedido do Silvan (2026-09-10, mesmo dia): "Vamos colocar o valor da licença anual. O
usuário poderá optar em pagar anualmente ou mensalmente." Decisões tomadas com o
Silvan antes de implementar: (1) o valor anual é **independente** do mensal (não é
calculado como desconto - o dono digita o valor à parte); (2) ao pagar anual, o
calendário mensal continua existindo (12 registros), só que todos nascem "pago=True"
de uma vez, com o valor anual **rateado** em 12 (só para exibição, ver
`origem_anual`); (3) o **próprio médico** escolhe o ciclo (mensal/anual) na tela
"Minha licença", sem depender do dono; (4) a cobrança real no Mercado Pago é
**pagamento único** (Checkout Pro, mesmo mecanismo já usado no mensal - decisão
explícita do Silvan de NÃO usar assinatura recorrente/Preapproval por enquanto); (5)
o médico só pode trocar de ciclo (em qualquer direção) quando **não há mês anterior
ao vigente em aberto** - o mês vigente em aberto não atrapalha a troca; (6) ao
escolher "anual", o **próprio médico gera a cobrança na hora** (autoatendimento -
diferente do fluxo mensal, onde é sempre o dono quem gera a cobrança).

**Modelo de dados** (`app/models.py`, migração em `migrar_banco.py`):
- `PlataformaConfig.valor_licenca_anual_padrao` - valor anual padrão global,
  configurado pelo dono em Configurações (ao lado do valor mensal padrão já
  existente). Em branco até o dono preencher (nenhum médico pode escolher "anual"
  enquanto estiver vazio, nem globalmente nem individualmente).
- `Usuario.ciclo_licenca` (`"mensal"` por padrão, ou `"anual"`) e
  `Usuario.valor_licenca_anual` (mesmo padrão de "fotografia" de
  `valor_licenca_mensal` - nasce do padrão global no momento em que o médico escolhe
  "anual" pela primeira vez, dono pode reajustar depois em `/dono/usuarios`).
- `Usuario.pode_trocar_ciclo_licenca()` - True quando não há `LicencaPagamento` não
  pago com `mes` anterior ao mês vigente.
- `LicencaPagamento.origem_anual` (boolean) - True nos 12 meses gerados por um
  pagamento anual confirmado, para diferenciar de um mês pago avulso no calendário.
- `gerar_ciclo_anual_pago(usuario, mes_inicio, valor_anual)` - cria/atualiza os 12
  `LicencaPagamento` a partir de `mes_inicio` como pagos, com o valor rateado.

**Fluxo de cobrança** (mesmo padrão "fotografia"/pagamento único já usado no
mensal, ver `app/mercadopago_integration.py`):
- `criar_preferencia_pagamento_anual(pagamento, valor_anual)` - gera uma preferência
  Checkout Pro cobrando o valor anual de uma vez, usando o `LicencaPagamento` do
  PRIMEIRO mês do ciclo (o mês vigente) como "âncora" (mesmo registro que guarda
  `mp_preference_id`/`mp_init_point`) - `external_reference` no formato
  `"licenca_anual:<id>"` (diferente de `"licenca_pagamento:<id>"` do mensal), para o
  webhook (`app/routes_pagamentos_webhook.py`) saber que precisa chamar
  `gerar_ciclo_anual_pago` para os 12 meses ao confirmar, em vez de marcar só aquele
  registro como pago.
- Nova rota do médico: `POST /equipe/minha-licenca/ciclo`
  (`medico.licenca_escolher_ciclo`) - troca `ciclo_licenca` (com a checagem de
  `pode_trocar_ciclo_licenca()`) e, ao trocar PARA "anual", já chama
  `criar_preferencia_pagamento_anual` na hora (autoatendimento) - se o Mercado Pago
  não estiver configurado ou a chamada falhar, o ciclo ainda assim muda para
  "anual" (com aviso), e o link pode ser gerado depois reabrindo a tela, ou pelo
  dono (ver abaixo).
- Nova rota do dono (fallback, caso o médico não consiga gerar sozinho): `POST
  /dono/usuarios/<id>/licenca/pagamentos/<id>/cobrar-anual`
  (`dono.usuario_licenca_pagamento_cobrar_anual`), só habilitada quando
  `usuario.ciclo_licenca == "anual"`.

**Telas atualizadas**:
- `medico/minha_licenca.html`: mostra o ciclo atual, um botão para trocar (ou o
  motivo de não poder trocar, se houver pendência anterior), o valor anual/mensal
  conforme o ciclo, um card de "Pagamento anual pendente" com o botão "Pagar agora"
  quando aplicável, e um badge "Anual" nos meses do calendário pagos via ciclo
  anual.
- `dono/dashboard.html` (aba Configurações, print enviado pelo Silvan): novo campo
  "Valor anual padrão (R$)" ao lado do "Valor mensal padrão" já existente.
- `dono/usuarios.html`: novo campo de valor anual individual (ao lado do mensal) e
  um badge mostrando o ciclo de cada médico.
- `dono/usuario_licenca_pagamentos.html`: badge do ciclo do médico, botão "Gerar
  cobrança anual" (em vez do mensal) quando o médico está em ciclo anual, e o mesmo
  badge "Anual" nos meses pagos por essa via.

Testes rodados (scripts ad-hoc criados e apagados nesta rodada, sem depender de
credenciais reais da Meta/Mercado Pago): confirmam que (1) o médico consegue trocar
para anual e o valor nasce do padrão global; (2) sem Mercado Pago configurado, a
troca de ciclo acontece mesmo assim, só com aviso; (3) a troca de volta para mensal
funciona sem pendência; (4) `gerar_ciclo_anual_pago` (simulando o webhook) marca
corretamente os 12 meses como pagos, com `origem_anual=True` e o valor rateado; (5)
com um mês ANTERIOR ao vigente em aberto, a troca de ciclo é recusada com a
mensagem correta, e `ciclo_licenca` não muda. Também rodadas as suítes já
existentes de licença (`test_licenca_medico.py`,
`test_licenca_pagamento_valor_e_gateway.py`) - todas passando, sem regressão no
fluxo mensal. `test_smoke.py` continua com a mesma falha pré-existente já
documentada (`colonoscopia_id`, linha ~1298), não relacionada a esta mudança.

**Pendência para o Silvan**: configurar o valor anual padrão em
Configurações (aba do print que você mandou) antes que qualquer médico consiga ver
a opção de cobrança anual em "Minha licença" - hoje esse campo nasce vazio.

## Setup do Mercado Pago (teste) - BLOQUEADO em 2026-09-11, ver antes de mexer

Depois de implementada a feature de licença anual, o Silvan começou a configurar o
Mercado Pago de verdade (Checkout Pro, API de Preferências) para testar o fluxo de
ponta a ponta. Ao longo do processo foram encontrados e corrigidos vários problemas
de configuração (documentados abaixo, já resolvidos), mas o teste final ficou
travado num erro que parece ser do lado do Mercado Pago, não do código nem da
configuração local. Isto NÃO é um bug no código do MedIA - os testes automatizados
de `criar_preferencia_pagamento`/`criar_preferencia_pagamento_anual` e do webhook
continuam passando.

**Problemas já identificados e corrigidos nesta configuração:**
1. Erro "Uma das partes com as quais você está tentando efetuar o pagamento é de
   teste" ao pagar com o cartão de teste estando logado com a conta REAL do
   Mercado Pago (como comprador) ou usando um Access Token da conta principal do
   Silvan (mesmo gerado como "de teste") como vendedor. Correção: é preciso usar
   duas identidades de teste dedicadas, criadas em Developers → "Contas de teste" -
   uma "Seller Test User" (vendedor) e uma "Buyer Test User" (comprador). O token
   correto a usar no `MERCADOPAGO_ACCESS_TOKEN` do Render é o token de **produção**
   de uma aplicação criada estando LOGADO como a Seller Test User (a própria
   identidade já é sandbox, então usa-se a credencial "de produção" dela, não a
   "de teste" dela). O Mercado Pago criou automaticamente uma aplicação
   "TestApp-33941ca7" sob essa identidade.
2. Webhook da aplicação de teste veio com a URL incompleta
   (`https://media-dev.onrender.com/webhooks/`, faltando `/mercadopago`) e com o
   evento errado marcado ("Vinculação de aplicações"/"Alertas de fraude"; o correto
   para o código atual, que consulta `GET /v1/payments/{id}`, é **"Pagamentos
   (legacy)"** - NÃO "Order (Mercado Pago)", que é da API de Orders, incompatível
   com o código atual). Corrigido manualmente na tela de Webhooks da aplicação, e a
   "Assinatura secreta" gerada foi colocada em `MERCADOPAGO_WEBHOOK_SECRET` no
   Render.
3. Preference-id "grudado": reabrir uma aba/link de pagamento antigo depois de
   trocar o Access Token no Render continua usando a preferência antiga (criada
   com o token errado) - é preciso gerar uma cobrança NOVA depois de qualquer troca
   de credencial para obter um preference-id novo.
4. Cartão de teste usado: Visa `4235 6477 2802 5682`, validade `11/30`, CVV `123`,
   nome do titular `APRO` (simula aprovação), CPF `123.456.789-09`.

**Bloqueio atual (não resolvido):** com a Seller Test User configurada
corretamente e uma cobrança nova gerada, a tela de checkout ("Revise o seu
pagamento") sempre trava com o botão "Pagar" desabilitado (cinza), mesmo com todos
os dados do cartão preenchidos corretamente. O console do navegador (F12) mostra
sempre o mesmo erro, em qualquer situação testada:

```
Executing inline script violates the following Content Security Policy directive
'script-src ... strict-dynamic ... unsafe-eval https: unsafe-inline ...'. Note
that 'unsafe-inline' is ignored if either a hash or nonce value is present in
the source list. The action has been blocked.
```

Às vezes acompanhado de `requestStorageAccessFor: ... Permission denied.` Esse
erro parece ser a própria página do Mercado Pago servindo um header de CSP
incompatível com o script inline que ela mesma tenta executar para habilitar o
botão de pagamento - ou seja, um problema do lado da infraestrutura de teste do
Mercado Pago, não algo configurável por nós.

Hipóteses já testadas e DESCARTADAS como causa (todas reproduzem o mesmo erro):
- Cartão de teste diferente (testado Visa e outro bandeira/cartão salvo) - mesmo
  erro.
- Extensões do Chrome - removidas 3 extensões sinalizadas como malware pelo
  próprio Chrome (Downloader de vídeo definitivo, Tube Video Downloader, Video
  Downloader Pro) por segurança, mas não eram a causa (já estavam desativadas).
- Política de TI da INFLOR no Chrome (`chrome://policy`) - conferida, só tem
  regras inofensivas de rede local e restauração de abas, nada de proxy/CSP/DLP.
- Navegador: mesmo erro no Chrome E no Edge.
- Janela anônima/InPrivate vs. janela normal (perfil separado) - mesmo erro nos
  dois casos.
- Recriar a aplicação do zero na Seller Test User (nova aplicação, novo Access
  Token, novo Webhook) - mesmo erro persiste na aplicação nova.
- Testado também no celular (fora da rede da empresa, dados móveis) - lá o erro
  foi diferente ("é de teste", por ter tentado pagar como convidado sem logar como
  Buyer Test User primeiro), então esse teste específico não foi conclusivo sobre
  o CSP, mas todos os testes no computador (onde o login como Buyer Test User FOI
  feito corretamente antes de abrir o link) bateram nesse mesmo erro de CSP.

**Próximos passos sugeridos (ainda não feitos, decisão pausada pelo Silvan em
2026-09-11):**
- Abrir chamado no suporte oficial do Mercado Pago relatando esse erro de CSP
  específico (prints e texto do erro disponíveis).
- Como teste adicional (não feito ainda): tentar com um Access Token de PRODUÇÃO
  real (fora do sandbox/Seller Test User) para confirmar se o problema é exclusivo
  do ambiente de teste deles ou acontece também fora dele.
- Não há nada pendente do lado do código do MedIA para este bloqueio - é
  puramente uma questão de configuração/infra do lado do Mercado Pago a ser
  resolvida com o suporte deles antes de retomar o teste end-to-end.

## 6ª rodada (2026-09-11) — causa raiz da boas-vindas sem chegar, menu do WhatsApp simplificado, aviso ao médico

### Convenção nova a partir desta rodada: documentar toda alteração aqui

Pedido explícito do Silvan: a partir de agora, **toda alteração de código feita numa sessão precisa ser documentada neste arquivo** (`HANDOFF_CHAT.md`), não só quando a sessão está prestes a terminar - é assim que ele acompanha o que foi mudado e retoma o trabalho em qualquer sessão nova.

### Diagnóstico: mensagem de boas-vindas do WhatsApp não chegava

Silvan cadastrou um médico de teste (`/cadastro`, papel "Médico(a)") com telefone preenchido e a mensagem de boas-vindas (`enviar_boas_vindas_whatsapp`, template `boas_vindas_clinica`) não chegou. Investigação, sem nenhuma mudança de código (o problema era de configuração na Meta, não no MedIA):

- As variáveis de ambiente no Render (`WHATSAPP_META_ACCESS_TOKEN`, `WHATSAPP_META_PHONE_NUMBER_ID`, `WHATSAPP_META_TEMPLATE_BOAS_VINDAS` e as demais) já estavam todas configuradas corretamente.
- O código (`app/whatsapp_envio.py`) só registra log quando a chamada à Graph API FALHA (HTTP >= 400) ou quando falta configuração - quando a Meta aceita a chamada (retorna sucesso), a função não loga nada, o que sozinho não prova sucesso de entrega.
- **Causa raiz encontrada**: a conta comercial do WhatsApp ("Silmaroli", em developers.facebook.com → Media → Casos de uso → Conectar no WhatsApp → Personalizar → Etapa 2. Configuração da produção) não tinha **forma de pagamento cadastrada**. Mensagens **iniciadas pela empresa** (todo template fora da janela de 24h, que é o caso de TODOS os avisos proativos do MedIA - boas-vindas, preparo cadastrado, agendamento criado, resposta de pergunta fora da janela) exigem forma de pagamento configurada na conta - sem isso, a Meta aceita a chamada da API mas a mensagem não é entregue, sem gerar erro nenhum do lado do código.
- **Resolvido**: Silvan cadastrou um cartão em "Adicione informações de pagamento para enviar mensagens iniciadas pela empresa" (Billing Hub do Meta Business Manager). Item concluído com sucesso ("Pagamento adicionado").
- **Pendência**: falta repetir um cadastro de teste (ou usar o testador "Enviar mensagem" da própria tela da Meta) para confirmar que a mensagem chega agora. Se algum dia isso voltar a "sumir" sem erro no log, verificar de novo essa forma de pagamento antes de qualquer outra hipótese.

### WhatsApp do paciente: menu numerado removido, pergunta direta

Pedido do Silvan: depois que o paciente se identifica (CPF + data de nascimento) e o exame em foco é resolvido, ele não deve mais ver um menu ("1) Ver informações do preparo / 2) Fazer uma pergunta / 3) Trocar de exame") - deve poder digitar a pergunta diretamente.

**Implementado em `app/whatsapp_conversa.py`**:
- Removidas as opções "1) Ver informações do preparo" e "2) Fazer uma pergunta" (e toda a lógica de estado "aguardando_pergunta" que dependia de digitar "2" antes) - a mensagem mostrada depois de identificado (ou depois de escolher o exame, quando há mais de um) já convida direto: "Pode digitar sua pergunta sobre o preparo deste exame."
- "3) Trocar de exame" continua existindo (só aparece/funciona quando o paciente tem mais de um exame ativo), mas agora é acionado pela palavra **"trocar"** (case-insensitive) digitada como mensagem, em vez do número "3" de um menu que não existe mais. Quando há mais de um exame ativo, a mensagem de convite à pergunta menciona esse comando; com um só exame ativo, não menciona (não faz sentido).
- Coluna `ConversaWhatsapp.aguardando_pergunta` no banco não foi removida (evita migração), só deixou de ser usada no código - mesmo padrão já usado antes com `Paciente.eh_teste`.
- `MENSAGEM_PEDIR_PERGUNTA` (antiga mensagem de "digite sua pergunta, ou 0 para cancelar") foi removida; `_texto_pedir_pergunta()` (nova função) monta essa mensagem dinamicamente, com ou sem a menção ao comando "trocar".
- Testes reescritos: `test_whatsapp_identificacao.py` e `test_whatsapp_pergunta.py` (removidos os testes do menu antigo/"2"/"0" de cancelar; adicionados testes do convite direto e do comando "trocar", incluindo em maiúsculas).

**Pendência**: a suíte de testes não pôde ser executada nesta sessão porque o `device_bash` na máquina do Silvan estava indisponível (mesmo bug do Windows já visto antes) - os dois arquivos de teste foram reescritos "no papel" (lógica revisada com cuidado, sem rodar de verdade) e entregues direto na pasta via `device_commit_files`. **Rodar localmente antes de subir para produção**: `python test_whatsapp_identificacao.py`, `python test_whatsapp_pergunta.py`, e a suíte completa (`test_smoke.py`/`test_smoke_final.py`) para garantir que nada mais dependia do menu antigo.

### Aviso ao médico por WhatsApp quando chega pergunta nova (complementa o push do PWA)

Pedido do Silvan: quando um paciente faz uma pergunta (por WhatsApp ou pela área web), o médico responsável deve ser avisado também por WhatsApp, não só pelo push do PWA (Fatia 8, ver seção acima - que continua existindo, sem mudança).

**Implementado em `app/push_notificacoes.py`** (mesmo ponto central já chamado pelos três lugares que criam `PerguntaPendente`: `app/routes_paciente.py` x2 e `app/whatsapp_conversa.py`):
- `notificar_equipe_nova_pergunta(pergunta)` agora, além do push (se VAPID configurado), também chama a nova função `_notificar_whatsapp_medicos(pergunta, usuarios_ids)` - os dois canais são independentes (um falhar ou estar desconfigurado não afeta o outro).
- Reaproveita a MESMA lista de destinatários já calculada por `_usuarios_para_notificar` (só o(s) médico(s) responsável(is) pelo exame da pergunta, ou médicos com `perm_pacientes` para pergunta geral - a mesma regra que decide o que cada médico vê em `/equipe/perguntas`).
- **Decisão explícita do Silvan**: por ora, texto livre (sem template aprovado na Meta) - `enviar_mensagem_whatsapp(medico.telefone, texto=...)` sem `content_variables`, forçando o caminho de texto livre. Isso significa que esse aviso só chega de fato se o médico tiver mandado mensagem para o número da clínica nas últimas 24h - fora dessa janela (o caso mais comum), a Meta recusa e o aviso simplesmente não sai, sem quebrar nada (mesmo padrão de "falha aberta" do resto do projeto).
- **Se isso se mostrar pouco confiável na prática**: o próximo passo é criar um template aprovado dedicado (mesmo padrão dos outros avisos: boas-vindas, preparo cadastrado, agendamento criado), o que exige submeter à Meta e esperar aprovação antes de funcionar de forma confiável independente da janela de 24h.

### Correção: pergunta repetida (já cadastrada na base de conhecimento) ia pra IA de novo, em vez de responder automático

Silvan reparou que, mesmo com a pergunta já cadastrada na base de conhecimento (FAQ) - inclusive uma essencialmente idêntica a uma já respondida antes -, o sistema chamava a IA de novo a cada vez, e a pergunta ficava pendente de aprovação do médico de novo, em vez de devolver a resposta já cadastrada direto pro paciente.

**Causa**: por decisão de design de uma rodada anterior (documentada em comentário no próprio código), a IA era **sempre** consultada primeiro - a base de conhecimento (FAQ) e as respostas prontas de alimento/medicamento só entravam como alternativa quando a IA não estava configurada ou não respondia. Isso significava que toda pergunta ia pra IA, mesmo repetindo uma já respondida, gastando uma chamada de IA à toa e exigindo aprovação do médico de novo.

**Corrigido** (inverte a ordem - pedido explícito do Silvan) em `app/routes_paciente.py` (`chat()`, POST) e `app/whatsapp_conversa.py` (`_responder_pergunta`): agora a base de conhecimento (`app.faq_engine.buscar_resposta`) e as respostas prontas de alimento/medicamento são consultadas **primeiro**; só quando nada bate é que a IA é consultada (com a resposta dela continuando pendente de aprovação do médico, como antes - isso não mudou). Vale lembrar uma regra que já existia em `app.faq_engine.buscar_resposta` e continua valendo: FAQs geradas pela própria IA só são reaproveitadas por **igualdade exata** (depois de normalizar acentuação/pontuação/maiúsculas) - nunca por semelhança aproximada, porque a resposta da IA costuma depender de um detalhe específico da pergunta original (ex.: "gatorade de uva" vs "gatorade de limão"). FAQs cadastradas manualmente pela equipe continuam usando a comparação por semelhança normal.

- Testes: `test_whatsapp_pergunta.py` ganhou dois testes novos ao final, usando `unittest.mock.patch` em `app.whatsapp_conversa.responder_com_ia` para confirmar o ordenamento na prática (a IA não é chamada quando a FAQ já responde; a IA é chamada quando nada bate) - sem o mock não dava pra provar isso, já que a IA sempre retorna `None` no ambiente de teste (sem `ANTHROPIC_API_KEY`/`OPENAI_API_KEY`) independente da ordem.
- **Pendência**: só o lado do WhatsApp ganhou esse teste de regressão com mock; o equivalente para `app/routes_paciente.py:chat()` (área web) não foi testado automaticamente nesta rodada (exigiria simular a rota HTTP completa, com login de paciente) - a mudança de código lá é estruturalmente a mesma, mas vale confirmar manualmente ou pedir um teste dedicado numa próxima rodada.
- Como na correção anterior desta rodada, a suíte completa não pôde ser executada aqui (`device_bash` continua indisponível na máquina do Silvan) - rodar localmente antes de subir pra produção: `python test_whatsapp_pergunta.py`, `python test_whatsapp_identificacao.py`, e a suíte completa (`test_smoke.py`/`test_smoke_final.py`).

### Correção: conversa de WhatsApp "ficava logada" no primeiro exame quando um segundo exame surgia depois

Silvan reportou (com prints da conversa de WhatsApp e do painel "Meu painel", mostrando 2 exames agendados) que o WhatsApp sempre continuava se referindo ao primeiro exame resolvido na identificação, mesmo já tendo um segundo exame agendado. Hipótese dele para resolver: pedir CPF + data de nascimento de novo a cada mensagem.

**Causa**: `ConversaWhatsapp.agendamento_id` é fixado uma vez (na identificação, ou depois do comando "trocar") e não é limpo automaticamente. Isso por si só é o comportamento correto e intencional (é o que dá a conveniência de não precisar se identificar de novo a cada mensagem) - o problema real é que, quando um SEGUNDO exame passa a existir DEPOIS que a conversa já tinha fixado o primeiro (sessão ainda não expirou), o único aviso de que agora existe outro exame era um lembrete genérico ("Ou digite *trocar* para mudar de exame"), fácil de não notar - nada nomeava explicitamente qual era esse outro exame.

**Descartada a sugestão do próprio Silvan** ("sempre pedir CPF e data de nascimento") - isso destruiria a conveniência da sessão já identificada (o paciente teria que se reidentificar em toda mensagem) só para resolver um problema de aviso pouco visível.

**Corrigido em `app/whatsapp_conversa.py`** (`_texto_pedir_pergunta`, chamada tanto depois de escolher/fixar um exame quanto depois de responder qualquer pergunta): agora, sempre que houver mais de um exame ativo, a mensagem **nomeia explicitamente** o(s) outro(s) exame(s) ("Você também tem agendado: Teste de Hidrogênio / Metano Expirado — 16/09/2026. Digite *trocar* para falar sobre outro exame."), em vez de só mencionar o comando genericamente. A lista de exames ativos é recalculada do banco a cada mensagem (`_agendamentos_ativos`, já existia assim) - então um exame novo aparece automaticamente nomeado na primeira resposta depois de ser criado, sem precisar de nenhuma ação extra do paciente nem reidentificação.

- Testes: `test_whatsapp_identificacao.py` ganhou um novo bloco (item "4b") que identifica o paciente com um só exame ativo, cria um segundo agendamento DEPOIS (simulando exatamente o cenário relatado), e confirma que a próxima pergunta (a) não volta a pedir CPF, (b) nomeia o novo exame explicitamente com sua data, e (c) mantém o `agendamento_id` fixado no exame antigo até o paciente digitar "trocar".
- **Pendência**: mesma limitação de sempre - `device_bash` continua indisponível na máquina do Silvan nesta rodada, então o teste foi escrito "no papel" (revisado com cuidado, sem execução real). Rodar localmente antes de subir pra produção: `python test_whatsapp_identificacao.py` (e a suíte completa, `test_whatsapp_pergunta.py` / `test_smoke.py` / `test_smoke_final.py`).

### Texto da mensagem de boas-vindas reescrito (diferente para médico e para paciente real)

Pedido do Silvan: trocar o texto da mensagem de boas-vindas que o médico recebe no próprio cadastro (print da conversa + print da tela de edição do template na Meta) para um texto mais detalhado, explicando o fluxo de teste (cadastrar preparo via PDF, criar agendamento para o paciente de teste). Esclarecido antes de implementar: esse texto novo é específico do médico (fala de "seus pacientes", "paciente de teste") e não faz sentido para um paciente de verdade - a solução manteve os dois públicos com o MESMO template, só variando o trecho da 2ª variável.

**Implementado em `app/whatsapp_envio.py`** (`enviar_boas_vindas_whatsapp`) - texto refinado pelo Silvan numa segunda passada na mesma rodada (com quebras de linha e lista numerada):
- O corpo fixo do template (que precisa ser reeditado/reaprovado na Meta) muda de "Este é o WhatsApp da clínica - salve este número..." para (`\n` = quebra de linha real, a Meta aceita isso no corpo do template):
  ```
  Olá, {{1}}! Tudo bem?
  Este é o WhatsApp da MedIA — {{2}}

  Qualquer dúvida, estamos por aqui!
  ```
- `aviso_extra` (a 2ª variável) passou a ter um padrão não-vazio (`_AVISO_PADRAO_PACIENTE` = "Salve este número para tirar dúvidas sobre o preparo dos seus exames.") em vez de mandar um espaço em branco - antes esse texto ficava FIXO no corpo, agora ele mora na variável para o caso do paciente real.
- Chamada do lado do médico (`app/routes_auth.py:cadastro()`) atualizada com o texto final pedido pelo Silvan (com lista numerada, e depois ajustada de novo na mesma rodada para nomear os menus certos - "Exames & preparo" e "Agendar exame", exatamente como aparecem na barra lateral, ver `app/templates/base.html`):
  ```
  seus pacientes irão conversar com este número pelo WhatsApp.
  O MedIA já criou um paciente de teste no sistema com os dados necessários para você realizar os testes. Agora você deverá:

  1. Cadastrar um modelo de preparo, importando um PDF no menu "Exames & preparo".
  2. Criar um agendamento para o seu paciente de teste no menu "Agendar exame".
  ```
  Mensagem final vista pelo médico (juntando corpo fixo + esse trecho): "Olá, Silvan Oliveira! Tudo bem?\nEste é o WhatsApp da MedIA — seus pacientes irão conversar com este número pelo WhatsApp.\nO MedIA já criou um paciente de teste no sistema com os dados necessários para você realizar os testes. Agora você deverá:\n\n1. Cadastrar um modelo de preparo, importando um PDF no menu \"Exames & preparo\".\n2. Criar um agendamento para o seu paciente de teste no menu \"Agendar exame\".\n\nQualquer dúvida, estamos por aqui!"
- Chamada do lado do paciente real (`app/routes_auth.py:cadastro_paciente_global`, sem passar `aviso_extra`) não precisou mudar - cai automaticamente no padrão novo.

**Pendência para o Silvan**: editar o template `boas_vindas_clinica` no WhatsApp Manager da Meta (mesma tela do print) com o novo corpo acima (com as quebras de linha), e reenviar para aprovação (edição de corpo de template sempre exige reaprovação). Amostras de variável sugeridas para a Meta analisar: `{{1}}` = "João Silva", `{{2}}` = "Salve este número para tirar dúvidas sobre o preparo dos seus exames." (o texto do paciente, mais neutro para a análise da Meta do que o do médico).

- Sem teste automatizado dedicado nesta rodada (é só uma troca de texto/parâmetro, sem lógica condicional nova para cobrir) - confirmar visualmente depois que o template for reaprovado: cadastro de médico com telefone deve receber o texto novo (com a lista numerada do fluxo de teste), cadastro de paciente real deve receber o texto padrão (sem falar de teste/PDF/agendamento).
- Template enviado para análise na Meta nesta rodada (via `boas_vindas_clinica`, corpo/amostras conferidos junto com o Silvan antes do envio).

### Tela "Novo modelo de preparo": só aparece a opção de importar por PDF (Excel escondido)

Pedido do Silvan (print da tela): o botão de importação mostrava "Importar de um Excel ou PDF" e o campo de arquivo aceitava `.xlsx` ou `.pdf` - ele quer que só apareça a opção de PDF.

**Implementado em `app/templates/medico/preparo_modelo_form.html`** - mudança só de front-end/apresentação, nada de backend:
- Texto do botão que abre o popup: "Importar de um Excel ou PDF" → "Importar de um PDF".
- Título do popup e o parágrafo de instrução dentro dele: removida toda menção a planilha/`.xlsx`/colunas - agora só fala do PDF (lido direto por IA).
- `accept` do campo de arquivo (`input type="file"`): de `".xlsx,.pdf"` para só `".pdf"` - o seletor de arquivo do navegador não deixa mais escolher uma planilha nessa tela.
- **Nada mudou no backend** (`app.routes_medico.preparo_modelos_importar_xlsx` continua aceitando `.xlsx` normalmente, se algum dia precisar reativar a opção ou alguém chamar a rota diretamente) - é só a tela que deixou de oferecer essa opção visualmente, a pedido do Silvan.
- O checkbox "Usar IA para extrair" (que só faz sentido para PDF) já tinha lógica de JS que o esconde quando o arquivo não é `.pdf` - como agora só PDF é aceito, ele passa a aparecer sempre, sem precisar de nenhuma mudança nesse trecho.

- Sem teste automatizado (é só texto/atributo HTML) - confirmar visualmente que o botão/popup mostram só a opção de PDF, e que a importação de PDF continua funcionando normalmente (comportamento inalterado, só a apresentação mudou).

### Importar PDF de preparo também pelo celular (menu reduzido do médico)

Pedido do Silvan: hoje "Exames & preparo" no menu reduzido do celular só mostra um aviso dizendo que a configuração deve ser feita pelo computador (decisão da rodada anterior, ver seção "'Exames & preparo' no celular do médico leva a um aviso, não à tela real" acima) - ele quer permitir importar um PDF direto por ali também. Motivo prático: a própria mensagem de boas-vindas do WhatsApp (ver seção "Texto da mensagem de boas-vindas..." acima) já orienta o médico a "cadastrar um modelo de preparo importando um PDF" - e ele lê essa mensagem no celular, não seguido de estar no computador.

**Esclarecido antes de implementar** (pergunta feita ao Silvan): importar um PDF sempre cai na MESMA tela de revisão completa usada no cadastro manual (todas as abas: cortes, medicamentos, alimentos etc.) - não existe uma tela de revisão separada só pra PDF. Confirmado: manter o aviso na tela mobile (o cadastro 100% manual do zero continua desencorajado no celular), mas adicionar um botão "Importar de um PDF" nela - ao usar, o médico é levado pra tela de revisão completa mesmo assim (inevitável), só que chegando lá com um rascunho já preenchido pelo PDF, bem mais simples do que preencher tudo à mão no celular.

**Implementado:**
- **Novo partial `app/templates/medico/_importar_preparo_pdf.html`**: o popup "Importar de um PDF" (modal + campo de arquivo) e toda a lógica de JS de extração (streaming de progresso da IA, fallback de extração local com pdfjs, tratamento de erro de rede/timeout - ~230 linhas) foram extraídos de `preparo_modelo_form.html` para este partial, pra poder ser incluído em mais de uma tela sem duplicar o JS. Quem inclui o partial só precisa ter, antes dele, um botão que abra o modal (`data-bs-toggle="modal" data-bs-target="#modal-importar-xlsx"`).
- **`app/templates/medico/preparo_modelo_form.html`**: o popup e o JS de importação foram substituídos por `{% include "medico/_importar_preparo_pdf.html" %}` (dentro do mesmo `{% if not modelo %}` de antes) - comportamento na tela do computador **inalterado**, só deixou de duplicar o código.
- **`app/templates/medico/preparo_modelos_aviso_mobile.html`**: ganhou um botão "Importar de um PDF" (mesmo estilo do botão já usado em `preparo_modelo_form.html`) e o `{% include %}` do mesmo partial. O texto do aviso foi ajustado para deixar claro que só o cadastro manual do zero continua exigindo o computador ("Cadastrar ou editar um preparo do zero é mais delicado... Mas se você já tem o preparo em um PDF, pode importá-lo direto por aqui.").
- Ao concluir a extração com sucesso, o próprio JS do partial substitui a página inteira (`document.write`) pelo HTML que o servidor devolve (a tela de revisão) - funciona independente de qual tela (computador ou aviso mobile) chamou a importação, já que é a página toda que troca, não um trecho dela.
- Nenhuma mudança de backend/rota (`medico.preparo_modelos_importar_xlsx` continua exatamente igual) - é só uma mudança de onde, no front-end, o botão de importar aparece.

**Pendência**: sem teste automatizado dedicado (é extração de template/JS, sem lógica de servidor nova) - confirmar visualmente pelo celular: o botão "Importar de um PDF" aparece na tela de aviso, abre o popup, a extração funciona e leva pra tela de revisão completa; e, pelo computador, confirmar que `preparo_modelo_form.html` continua funcionando exatamente como antes (nada deveria ter mudado ali, é só reaproveitamento de código).

### Texto da mensagem "preparo cadastrado" também reescrito (orienta a cadastrar um agendamento, não mais a testar a IA)

Pedido do Silvan: agora que o fluxo do médico é cadastrar preparo → cadastrar agendamento (ver mudanças da mensagem de boas-vindas, acima), a mensagem que ele recebe assim que cadastra o modelo de preparo (`preparo_cadastrado_medico`) também precisava mudar - antes orientava a "testar o assistente de IA fazendo uma pergunta de teste em Testar IA nos meus preparos", agora deve orientar a cadastrar um agendamento para o paciente de teste.

**Implementado em `app/whatsapp_envio.py`** (`enviar_preparo_cadastrado_whatsapp`):
- Novo corpo aprovado: **"Boa notícia, {{1}}! Seu modelo de preparo foi cadastrado com sucesso.\nAgora você já pode continuar os seus testes: cadastre um agendamento para o paciente de teste (criado com o seu nome)."** - continua com uma única variável ({{1}} = nome do médico), só o texto fixo mudou.
- Sem mudança de assinatura/chamada - `app.routes_medico.preparo_modelos_novo` continua chamando igual, nada de código fora deste arquivo precisou mudar.

**Pendência para o Silvan**: editar o template `preparo_cadastrado_medico` no WhatsApp Manager da Meta com o novo corpo acima (com a quebra de linha) e reenviar para aprovação - mesmo procedimento já feito para `boas_vindas_clinica` nesta mesma rodada.

- Sem teste automatizado dedicado (é só troca de texto, sem lógica condicional nova) - confirmar visualmente depois que o template for reaprovado.

### Aviso de "pergunta nova" ao médico agora inclui link clicável direto para a tela

Pedido do Silvan (a partir dos prints do aviso "Nova pergunta de Silvan Oliveira: ... Responda em /equipe/perguntas."): incluir o link da APP e do menu direto nesse aviso de WhatsApp, em vez de só o caminho relativo (que não é clicável fora do site).

**Implementado em `app/push_notificacoes.py`**:
- Nova função `_link_perguntas()`: monta `f"{APP_URL_PUBLICA}/equipe/perguntas"` quando a env var opcional `APP_URL_PUBLICA` estiver configurada (ex.: `https://dev.media.med.br`); sem ela, cai no caminho relativo de sempre (`/equipe/perguntas`, sem link clicável) - mesmo padrão de falha aberta do resto do módulo.
- `_notificar_whatsapp_medicos` agora usa `_link_perguntas()` no texto, em vez do caminho relativo fixo.
- **Decisão técnica**: não usei `url_for(_external=True)` porque o projeto não tem `ProxyFix`/`SERVER_NAME`/`PREFERRED_URL_SCHEME` configurado (confirmado por busca no código) - atrás do proxy do Render, isso poderia gerar um link `http://` em vez de `https://`. Uma env var explícita evita esse risco.

**Pendência para o Silvan**: configurar a nova variável de ambiente `APP_URL_PUBLICA=https://dev.media.med.br` (ou o domínio correto do ambiente) no Render, para o link passar a aparecer no aviso - documentado também em `.env.example`. Sem essa variável configurada, o aviso continua chegando igual, só sem o link clicável (nada quebra).

- Sem teste automatizado dedicado (é só montagem de texto, sem lógica condicional nova) - confirmar visualmente depois que a env var for configurada em produção.

### Correção: resposta automática de alimento/medicamento (a partir do preparo) também passa a exigir aprovação do médico

Silvan reparou (com prints de uma conversa de WhatsApp em que "posso comer mandioca?" foi respondido na hora) que a resposta pronta de alimento/medicamento (calculada direto do preparo cadastrado, ver `app/faq_engine.py`) ia direto pro paciente sem passar por aprovação nenhuma - diferente da IA, que sempre fica pendente até o médico revisar. Explicação inicial dada a ele: essa resposta não vem da tela "Base de conhecimento da IA" (tabela `FaqItem`, que realmente estava vazia) e sim de um mecanismo separado que lê a lista de alimentos/medicamentos do preparo - não é vazamento de dados entre médicos, é o preparo do próprio médico. Mesmo assim, pedido explícito do Silvan: **por segurança, toda resposta - mesmo vindo certeira do preparo - deve passar por aprovação do médico na primeira vez; só pula a aprovação quando a pergunta já está na base de conhecimento (FAQ) dele**, ou seja, quando já foi aprovada antes (por ele ou por outra pergunta idêntica).

**Implementado** em `app/whatsapp_conversa.py` (`_responder_pergunta`) e `app/routes_paciente.py` (`chat()`, POST) - mesma mudança nos dois lugares (o do WhatsApp e o da área web do paciente):
- Antes: `faq_item` → responde direto; `resposta_alimento`/`resposta_medicamento` → também respondia direto; só a IA ficava pendente.
- Agora: só `faq_item` responde direto (é a única fonte já revisada por um humano antes). `resposta_alimento`/`resposta_medicamento` agora criam uma `PerguntaPendente` com `status="aguardando_aprovacao"` e a resposta pronta já preenchida em `resposta_sugerida_ia` (mesmo campo que a IA usa) - o paciente recebe a mensagem padrão de "recebemos sua pergunta, aguarde", e só depois que o médico aprovar (tela `medico/perguntas.html`, sem nenhuma mudança de fluxo aí) é que a resposta some para o paciente e a pergunta entra na FAQ - a partir daí, a mesma pergunta responde direto (pelo caminho `faq_item`).
- `ChatMensagem.origem` ganhou dois valores novos: `"alimento_aguard"` e `"medicamento_aguard"` (nomes encurtados de propósito - a coluna é `String(20)` e "medicamento_aguardando" por extenso não caberia). Valores antigos `"alimento"`/`"medicamento"` continuam existindo em registros anteriores a esta mudança (comentário atualizado em `app/models.py`).
- `app/templates/paciente/chat.html`: a mensagem de "já tenho uma resposta, mas precisa ser revisada pelo médico" (antes só para `origem == 'ia_aguardando'`) agora também vale para `alimento_aguard`/`medicamento_aguard` - sem isso o paciente veria a mensagem genérica de "não sei responder", que ficaria errada nesse caso (o sistema JÁ sabe a resposta, só está aguardando aprovação).
- `app/templates/medico/perguntas.html`: textos ajustados para não dizer mais que a seção "aguardando aprovação" é sempre da IA (agora pode ser do preparo também) - adicionado um badge "Automática (preparo cadastrado)" nos itens que não têm nenhuma resposta bruta de IA preenchida (`resposta_bruta_claude/chatgpt/gemini` todas vazias), e o rótulo do campo de edição virou genérico ("Resposta sugerida" em vez de "Rascunho final").

**Testes**: `test_whatsapp_pergunta.py` - o "Caminho 2" (pergunta sobre alimento cadastrado) foi reescrito: agora confirma que a pergunta NÃO é respondida na hora (mensagem de "encaminhada"), que cria uma `PerguntaPendente` com `status="aguardando_aprovacao"` e `resposta_sugerida_ia` já preenchida com o texto certo, e que o `ChatMensagem` fica com `origem="alimento_aguard"` e sem resposta ainda - depois marca essa pendente como "respondida" (simulando a aprovação do médico) só para continuar testando os cenários seguintes na mesma conversa, sem o aviso de "aguardando resposta" no meio.

- **Pendência**: o equivalente em `app/routes_paciente.py:chat()` (área web) não ganhou teste automatizado dedicado nesta rodada (mesma lacuna já registrada antes para esse arquivo) - a mudança é estruturalmente igual à do WhatsApp, mas vale confirmar manualmente. Rodar antes de subir pra produção: `python test_whatsapp_pergunta.py`, `python test_whatsapp_identificacao.py`, e a suíte completa (`test_smoke.py`/`test_smoke_final.py`) - `device_bash` continua indisponível na máquina do Silvan, então nada disso foi executado aqui.

### WhatsApp: paciente precisa digitar "1" antes de cada pergunta (evita que uma saudação solta seja tratada como pergunta nova)

Silvan reportou (com prints de uma conversa real) um efeito colateral do convite direto a perguntar (implementado mais acima nesta mesma rodada, quando o menu numerado foi removido): sem nenhuma barreira, digitar qualquer coisa - até um simples "Oi" - era tratado como pergunta nova e encaminhado pra equipe (chegando a avisar o médico por WhatsApp), poluindo a fila de `/equipe/perguntas` sem necessidade. Sugestão do próprio Silvan, que foi a implementada: acrescentar "Digite 1 para fazer uma nova pergunta" ao final do convite, forçando esse passo antes de aceitar qualquer texto como pergunta.

**Implementado em `app/whatsapp_conversa.py`** (`processar_mensagem`, na parte depois da identificação/escolha de exame):
- Reaproveitado o campo `ConversaWhatsapp.aguardando_pergunta` (`Boolean`, já existia no banco - tinha sido criado pro antigo menu numerado "2) Fazer uma pergunta", removido horas antes nesta mesma rodada, e ficou sem uso até agora) - **nenhuma migração de banco foi necessária**.
- `_texto_pedir_pergunta` (o convite mostrado depois de identificar/escolher exame/responder uma pergunta) trocou o texto de "Pode digitar sua pergunta..." para **"Digite *1* para fazer uma pergunta sobre o preparo deste exame."**.
- Nova constante `MENSAGEM_DIGITE_PERGUNTA` ("Pode digitar sua pergunta sobre o preparo deste exame.") - mostrada só depois que o paciente digita "1", confirmando que a PRÓXIMA mensagem será tratada como o texto da pergunta.
- Fluxo: paciente digita "1" → `aguardando_pergunta = True`, mostra `MENSAGEM_DIGITE_PERGUNTA`. Próxima mensagem → tratada como a pergunta em si (mesmo caminho de sempre: FAQ/alimento/medicamento/IA, ver seções acima), e `aguardando_pergunta` volta a `False`. Qualquer mensagem recebida SEM ter digitado "1" antes (saudação, comentário, etc.) só repete o convite - nunca cria `PerguntaPendente` nem `ChatMensagem`, nunca avisa a equipe. O comando "trocar" continua funcionando em qualquer momento (mesmo já tendo digitado "1"), e zera `aguardando_pergunta`.
- `MENSAGEM_PERGUNTA_VAZIA` simplificada para "Não recebi nenhum texto." (o texto anterior, "...Pode digitar sua pergunta sobre o preparo.", ficaria ambíguo agora que existe o passo do "1").
- `app/models.py`: comentário do campo `ConversaWhatsapp.aguardando_pergunta` atualizado pra descrever o novo uso (documentando também a origem/reaproveitamento do campo).

**Testes**: `test_whatsapp_identificacao.py` ganhou dois casos novos (4a e 4b) confirmando que uma saudação solta ("Oi") sem ter digitado "1" só repete o convite sem ativar `aguardando_pergunta`, e que digitar "1" ativa esse estado corretamente - e os testes existentes que checavam o texto antigo do convite ("Pode digitar sua pergunta") foram ajustados pra checar o texto novo ("Digite *1*"). `test_whatsapp_pergunta.py` (todos os caminhos que enviam uma pergunta de verdade) ganhou um `processar_mensagem(telefone, "1")` antes de cada pergunta enviada, pra continuar batendo com o fluxo real.

- **Pendência**: mesma de sempre - rodar `python test_whatsapp_identificacao.py`, `python test_whatsapp_pergunta.py` e a suíte completa antes de subir pra produção (não executados aqui, `device_bash` indisponível). Vale confirmar visualmente com uma conversa real de WhatsApp depois do deploy, já que esse fluxo teve várias idas e voltas no mesmo dia.

### Link do aviso de "pergunta nova" ajustado: /equipe/portal, domínio do Render como padrão

Depois de ver o aviso de WhatsApp em uso (print de uma conversa real), Silvan pediu para trocar o destino do link: em vez de `/equipe/perguntas` (na URL configurada em `APP_URL_PUBLICA`, ex. `https://dev.media.med.br`), o link deve apontar para `https://media-dev.onrender.com/equipe/portal`.

**Implementado em `app/push_notificacoes.py`** (`_link_perguntas`):
- Caminho trocado de `/equipe/perguntas` para `/equipe/portal`.
- A env var `APP_URL_PUBLICA` continua opcional e tem prioridade quando configurada, mas agora o padrão (sem ela) deixou de ser um caminho relativo sem link clicável - passou a ser o domínio de produção do Render (`https://media-dev.onrender.com`), então o aviso sempre chega com um link completo, mesmo sem nenhuma variável configurada.
- `.env.example` atualizado com a mesma explicação.

- Sem teste automatizado dedicado (é só montagem de texto/URL) - confirmar visualmente que o novo aviso de WhatsApp chega com `https://media-dev.onrender.com/equipe/portal` (ou o valor de `APP_URL_PUBLICA`, se configurada) e que o link abre a tela certa.

### Reorganização do menu lateral: "Portal de atendimento rápido", "Últimas respondidas" e "Base de conhecimento" saem do submenu "Médico + IA" - e o próprio menu "Médico + IA" é removido

Pedido do Silvan, em três mensagens ao longo do mesmo dia (com prints do menu lateral cada vez): primeiro tirar "Portal de atendimento rápido" e "Últimas respondidas" de dentro do submenu colapsável "Médico + IA" e colocá-los como itens diretos do menu, logo abaixo de "Meus exames agendados"; depois fazer o mesmo com "Base de conhecimento" (indo pra baixo de "Últimas respondidas"); e por fim, com o submenu já reduzido a só "Perguntas dos pacientes" e "Testar IA nos meus preparos", pediu pra **remover o menu "Médico + IA" por completo, com todos os seus submenus**.

**Implementado em `app/templates/base.html`** (estado final):
- Itens diretos do menu, na ordem: Meus exames agendados → **Portal de atendimento rápido** → **Últimas respondidas** → **Base de conhecimento** → Grupos de trabalho → Minha licença. O submenu "Médico + IA" (toggle colapsável + `#menuIA`) foi removido inteiramente, junto com a variável Jinja `grupo_ia` (usada só para manter esse submenu expandido) e a cópia mobile ("d-md-none") de "Testar IA nos meus preparos" que existia só para compensar o submenu ficar oculto no celular do médico.
- **As rotas não foram removidas** (mesmo padrão já usado em outros itens tirados do menu nesta mesma sessão, ver equipe_lista/filiais_lista) - `medico.perguntas_pendentes`/`perguntas_responder` e `medico.testar_ia` continuam funcionando normalmente por URL direta, só sem nenhum link no menu lateral agora. Quem precisa responder pergunta pendente no dia a dia tem "Portal de atendimento rápido" (mesma lista, mesmo formulário de resposta) ou o link do próprio aviso de WhatsApp/push.
- "Portal de atendimento rápido" continua sendo um dos 2 itens do menu reduzido do celular do médico (junto com "Meus exames agendados") - não leva a classe `oculto_no_celular_do_medico`. "Últimas respondidas" e "Base de conhecimento" continuam só em tablet/desktop (levam essa classe).

- Sem teste automatizado dedicado (é só reorganização de menu/HTML) - confirmar visualmente a nova ordem do menu, que o "Médico + IA" não aparece mais em nenhum tamanho de tela, e que `medico.perguntas_pendentes`/`medico.testar_ia` ainda abrem normalmente por URL direta.

### Encerramento automático da conversa de WhatsApp por inatividade (5 minutos)

Pedido do Silvan: hoje, depois que o paciente é identificado (CPF + data de nascimento) por WhatsApp, a conversa nunca é encerrada de verdade - só existia o `ConversaWhatsapp.expirada()` (4 horas), que é PASSIVO: só reseta a identificação, em silêncio, na PRÓXIMA mensagem que chegar, sem avisar nada e sem nunca apagar a linha se ninguém escrever de novo. Pedido: um timer de 5 minutos que encerra a conversa automaticamente, mandando uma mensagem avisando que está sendo encerrada - e sem precisar de template Meta aprovado para esse aviso.

**Por que não precisa de template**: o aviso de encerramento só é mandado 5 minutos depois da ÚLTIMA mensagem do paciente - ou seja, sempre bem DENTRO da janela de 24h de "reengajamento" da Meta, onde texto livre (`type: "text"`) é aceito sem restrição. Só mensagens iniciadas pela clínica FORA dessa janela (boas-vindas, agendamento criado etc.) precisam de template aprovado - não é o caso aqui.

**Como foi implementado** - como o Render (plano free, `media-dev`) só roda o web service do gunicorn (sem worker/cron job separado no `render.yaml`), a verificação roda como uma thread em segundo plano DENTRO do próprio processo da aplicação, iniciada uma única vez quando o app sobe:

- **`app/models.py`** (`ConversaWhatsapp`): novo `MINUTOS_INATIVIDADE_ENCERRAR = 5` e método `pronta_para_encerrar()` (mesmo padrão do `MINUTOS_EXPIRACAO`/`expirada()` já existentes, mas para este uso diferente - ver comentário no código).
- **`app/whatsapp_encerramento.py`** (novo arquivo): `_encerrar_conversas_vencidas()` varre TODAS as `ConversaWhatsapp` (em qualquer etapa - aguardando CPF, aguardando data de nascimento, ou já identificada), e para cada uma com `pronta_para_encerrar()` verdadeiro, manda a mensagem "Encerrando esta conversa por inatividade..." (texto livre, sem template) e apaga a linha do banco - a próxima mensagem que a pessoa mandar começa do zero (pede CPF de novo), como uma conversa nova. `iniciar_encerramento_automatico(app)` cria uma `threading.Thread` (`daemon=True`) que roda esse "tick" a cada 30 segundos (dorme 30s, verifica, repete) - só é chamada de fato quando `WHATSAPP_META_ACCESS_TOKEN` está configurado (senão nenhuma mensagem de WhatsApp seria enviada mesmo, então não há motivo pra rodar a thread - isso também é o que mantém os testes automatizados, que nunca configuram essa variável, livres dessa thread).
- **`app/__init__.py`** (`create_app`): chama `iniciar_encerramento_automatico(app)` uma vez, depois do `db.create_all()`.
- **`app/whatsapp_conversa.py`**: docstring do módulo atualizada mencionando esse encerramento ativo (para não confundir com o `expirada()` passivo, que continua existindo do mesmo jeito).

**Limite conhecido, aceito para o ambiente atual** (documentado no próprio código): se um dia o Render passar a rodar mais de um worker/processo do gunicorn (hoje só há um, ver `render.yaml`), cada processo teria sua própria thread e, numa janela de corrida rara, a mesma conversa vencida poderia ser encerrada (e avisada) por mais de um worker ao mesmo tempo. Não é um problema hoje.

**Testes**: novo `test_whatsapp_encerramento_automatico.py` - cria uma conversa "vencida" (6 minutos parada, ainda SEM identificação, para confirmar que vale em qualquer etapa) e uma "recente" (1 minuto parada), chama `_encerrar_conversas_vencidas()` (mockando `enviar_mensagem_whatsapp` para não tentar uma chamada de rede de verdade) e confirma: só a vencida recebe o aviso e é apagada, a recente continua intacta; e que `iniciar_encerramento_automatico()` NÃO cria nenhuma thread nova quando `WHATSAPP_META_ACCESS_TOKEN` não está configurado (caso dos testes).

- **Pendência**: mesma de sempre - `device_bash` ficou indisponível nesta rodada também, então nada disso foi executado de fato (só validado por leitura + `ast.parse` no ambiente de nuvem, que não tem as dependências do projeto instaladas). Tentei instalar as dependências (Flask etc.) no ambiente de nuvem para rodar os testes de verdade aqui mesmo, mas o mirror de pacotes disponível aceitou instalar `flask` mas recusou `flask-sqlalchemy` (parece haver uma lista de pacotes liberados, não é a PyPI completa) - sem conseguir instalar todas as dependências, não foi possível rodar nada além do syntax-check. Rodar `python test_whatsapp_encerramento_automatico.py` (e a suíte completa) antes de subir pra produção, e confirmar visualmente com uma conversa real de WhatsApp: iniciar uma conversa, parar de responder por 5+ minutos, e checar se a mensagem de encerramento chega e se a próxima mensagem depois disso volta a pedir CPF do zero.

### Nova funcionalidade: transcrição de áudio recebido por WhatsApp

Silvan perguntou o que acontece se o paciente mandar um ÁUDIO pelo WhatsApp em vez de texto - resposta: hoje (antes desta rodada) o sistema simplesmente IGNORAVA em silêncio (o webhook só reconhecia `type == "text"`, ver `_extrair_mensagens_de_texto` em `app/routes_whatsapp.py`), sem nenhuma orientação pro paciente. Perguntado se era viável transcrever o áudio, expliquei o caminho técnico (baixar da Graph API + transcrever via Whisper da OpenAI, reaproveitando o `OPENAI_API_KEY` já configurado) e os pontos de atenção (custo por minuto, confiabilidade da transcrição, precisar de um "plano B" se falhar) - Silvan confirmou que quer implementar.

**Implementado**:
- **Novo arquivo `app/whatsapp_audio.py`**: `texto_de_audio_whatsapp(media_id)` orquestra duas etapas - `_baixar_audio_whatsapp(media_id)` (duas chamadas à Graph API: busca a URL temporária da mídia, depois baixa o arquivo, ambas com o MESMO `WHATSAPP_META_ACCESS_TOKEN` já usado pelo envio de mensagens) e `transcrever_audio(audio_bytes, mime_type)` (manda pra Whisper da OpenAI, `model="whisper-1"`, `language="pt"` fixo, usando o MESMO `OPENAI_API_KEY` já usado pelo chat de dúvidas em `app/ia_preparo.py`). "Falha aberta" no mesmo padrão do resto do módulo de WhatsApp: sem qualquer uma das duas variáveis configurada, ou se qualquer etapa falhar (áudio corrompido, timeout, API fora do ar etc.), devolve `None` - nunca quebra o webhook. Limite de 20 MB por arquivo (a Whisper aceita até 25 MB).
- **`app/routes_whatsapp.py`**: `_extrair_mensagens_de_texto` renomeada para `_extrair_mensagens` e passou a reconhecer também `type == "audio"` (devolvendo o `media_id` do áudio em vez do texto, já que baixar/transcrever precisa de rede e não deveria acontecer dentro dessa função de leitura pura do payload). `webhook()`: quando a mensagem é áudio, chama `texto_de_audio_whatsapp` - se transcrever com sucesso, o texto reconhecido segue o MESMO caminho de sempre (`processar_mensagem`, como se tivesse sido digitado); se falhar (`None`), manda `MENSAGEM_AUDIO_NAO_TRANSCRITO` ("Não conseguimos entender esse áudio. Pode escrever sua mensagem em texto, por favor?") e não chama `processar_mensagem`.
- **`.env.example`**: nova nota na seção de WhatsApp explicando que a transcrição de áudio reaproveita o `OPENAI_API_KEY` já documentado mais abaixo (nenhuma variável nova).
- **`requirements.txt`**: comentário do `openai` atualizado mencionando este novo uso.

**Custo**: cada áudio transcrito é uma chamada paga à Whisper da OpenAI (cobra por minuto de áudio, valor baixo) - por ora NÃO é registrada em `app.custo_ia`/`ChamadaIA` (aquele módulo estima custo por TOKENS de entrada/saída, e a Whisper cobra por duração de áudio, um modelo de preço incompatível com a tabela atual) - o painel de custo por usuário do dono da plataforma não vai refletir esse gasto. Se isso importar no futuro, precisa de um campo/lógica de custo separado (por minutos, não por tokens).

**Testes**: novo `test_whatsapp_audio.py` - confirma a "falha aberta" (sem `OPENAI_API_KEY`/`WHATSAPP_META_ACCESS_TOKEN`, nunca quebra, sempre devolve `None`) e testa o webhook fim-a-fim com uma mensagem de áudio mockando `texto_de_audio_whatsapp` (nenhuma chamada de rede de verdade, nem à Meta nem à OpenAI): transcrição bem-sucedida encaminha o TEXTO pra `processar_mensagem` normalmente; transcrição falha manda o aviso de "não conseguimos entender" e NUNCA chama `processar_mensagem`.

- **Pendência**: mesma de sempre - `device_bash` indisponível, nada disso foi executado (só `ast.parse`). Rodar `python test_whatsapp_audio.py` (e a suíte completa) antes de subir pra produção, e testar na prática: mandar um áudio de voz real pro WhatsApp da clínica (com `OPENAI_API_KEY` configurada no Render) e confirmar que a transcrição funciona e que o fluxo de conversa continua normalmente a partir dali.

### Documento "Clara" (fluxo de segurança/atendimento) comparado ao sistema atual

Silvan mandou um PDF de produto ("Clara - Fluxo de segurança e atendimento no WhatsApp de preparo de exames", 13/09/2026) com 12 recomendações de fluxo (autenticação simplificada por nascimento+4 dígitos do CPF, fim do "digite 1", separação conversa/episódio, "número errado" como fluxo formal, responsável autorizado, reagendamento, IA só responde com conteúdo aprovado, LGPD/opt-in etc.). A pedido dele, comparei ponto a ponto com o código atual (sem alterar nada ainda) e entreguei um relatório (`analise_fluxo_clara_vs_atual.md`, enviado no chat, não commitado no repo) com nível de esforço por item e o que já está de acordo.

**Achado mais importante**: o encerramento automático por 5 minutos de inatividade implementado na seção anterior deste handoff está em **conflito direto** com a recomendação do documento (que quer o episódio ligado ao status do exame, não a tempo parado, e sem avisos espontâneos de "encerramos"). Ainda não decidido com o Silvan se isso muda.

Nenhum código foi alterado por causa deste documento nesta rodada - só a análise comparativa. Ver o arquivo `analise_fluxo_clara_vs_atual.md` (enviado ao Silvan) para o detalhe completo por item.

### Nova funcionalidade: parâmetro configurável de aprovação de respostas ao paciente

Pedido do Silvan: "Cria um parâmetro no sistema onde o médico pode escolher ou não se as perguntas do médico passam por aprovação. Se ativado, todas as perguntas passam por aprovação (como é hoje), senão a resposta já volta direto" - interpretado (confirmado pelo comportamento pedido) como: as respostas de alimento/medicamento (calculadas a partir do preparo) e as respostas geradas pela IA para PERGUNTAS DO PACIENTE, que hoje SEMPRE ficam pendentes de aprovação do médico antes de ir pro paciente (ver `app.whatsapp_conversa._responder_pergunta` e `app.routes_paciente.chat()`), passam a poder ir DIRETO pro paciente quando esse parâmetro está desativado. A FAQ (correspondência exata já aprovada antes) nunca passa por essa checagem — sempre foi e continua direta, com ou sem o parâmetro.

**Observação importante levantada durante a implementação**: este pedido está em tensão com uma recomendação do documento "Clara" (seção anterior deste handoff) — que diz que a IA só deveria responder sem revisão humana quando o conteúdo já foi explicitamente aprovado antes. Expliquei isso ao Silvan antes de implementar; ele confirmou "Pode implementar" mesmo assim.

**Onde mora o parâmetro** (mesmo padrão dual já usado em todo o sistema desde a Fatia 6 - Grupo quando há equipe, Usuario pessoal quando é conta solo):
- **`app/models.py`**: novo `Grupo.aprovacao_perguntas_paciente` (Boolean, `default=True`) e novo `Usuario.aprovacao_perguntas_paciente` (Boolean, `default=True`) - o padrão `True` preserva o comportamento de sempre pra quem nunca tocar nisso.

**Lógica de decisão** (compartilhada entre chat web e WhatsApp, pra não duplicar):
- **`app/routes_paciente.py`**: duas funções novas, ao lado de `_resolver_ancora` (mesmo par `grupo_id`/`criado_por_id` que já resolve pra quem endereçar a pergunta):
  - `exige_aprovacao_pergunta(grupo_id, criado_por_id)`: olha `Grupo.aprovacao_perguntas_paciente` (se há Grupo) ou `Usuario.aprovacao_perguntas_paciente` (se é conta solo); `True` por padrão/fallback.
  - `aprovar_pergunta_automaticamente(pergunta_pendente, resposta)`: equivalente automático do que `medico.perguntas_responder` faz quando o médico aprova manualmente - marca `status="respondida"`, `respondida_por="Sistema (aprovação automática desativada)"`, `respondida_em=agora`, e cria o `FaqItem` correspondente (pra próximas perguntas iguais responderem direto pela FAQ, igual a uma aprovação manual). Não manda WhatsApp aqui - quem chama já devolve o texto direto pelo canal certo.
  - `chat()`: nos dois pontos onde cria `PerguntaPendente` com resposta pronta (alimento/medicamento e IA), agora checa `exige_aprovacao_pergunta` antes de decidir entre "fica aguardando" (comportamento de sempre) ou "aprova automaticamente e mostra a resposta na hora" (`resposta_ia` preenchida, mesmo bloco de exibição do template que já existia, sem mudança no `chat.html`).
- **`app/whatsapp_conversa.py`** (`_responder_pergunta`): mesmíssima lógica, replicada pro canal WhatsApp (mesmo padrão de "replica sem importar" já usado nesse arquivo pra tudo o mais) - importa as duas funções novas de `app.routes_paciente`. Quando aprovado automaticamente, `pergunta_pendente_criada` volta `None` pro chamador (`processar_mensagem`) - não notifica a equipe (push/WhatsApp) porque não há ação pendente pra ela tomar.

**Onde o médico liga/desliga** - reaproveitei a própria tela "Perguntas pendentes" (`/equipe/perguntas`), por ser o lugar mais direto (em vez da tela "Dados Cadastrais", que exige Grupo e não existe pra conta solo):
- **`app/routes_medico.py`**: `perguntas_pendentes()` agora também calcula e passa `aprovacao_ativa` (lida do Grupo atual via `empresa_atual()`, ou da própria conta se solo) pro template. Nova rota `POST /equipe/perguntas/configuracao` (`perguntas_configuracao`) - liga/desliga o campo certo (Grupo ou Usuario) e redireciona de volta, com uma mensagem flash explicando o efeito.
- **`app/templates/medico/perguntas.html`**: novo card no topo da tela, com um switch (Bootstrap `form-switch`) "Exigir minha aprovação antes de responder o paciente" - muda na hora (`onchange="this.form.submit()"`, sem precisar de botão "Salvar" separado). Checkbox desmarcado não manda o campo no POST (padrão HTML) - a rota trata a AUSÊNCIA do campo como "desativar", sem precisar de `<input type="hidden">` auxiliar (evita o bug clássico de dois valores pro mesmo nome de campo).

**Testes**: novo `test_aprovacao_configuravel.py` - reaproveita o cenário do João/"Amendoim" (mesmo preparo cadastrado usado em `test_whatsapp_pergunta.py`), descobrindo o Grupo do João via `GrupoPaciente` (não fixa o nome do Grupo no teste). Confirma: (1) com o padrão de fábrica (`True`), nada muda - pergunta sobre alimento ainda fica "aguardando_aprovacao", igual sempre; (2) depois de desativar no Grupo, a MESMA pergunta já devolve a resposta direto pelo WhatsApp, sem aviso de "encaminhada"; (3) mesmo assim cria uma `PerguntaPendente` (auditoria), já nascendo com `status="respondida"` e `respondida_por` identificando que foi automático; (4) cria um `FaqItem` novo, igual uma aprovação manual criaria; (5) a conversa não trava esperando resposta depois disso - o próximo "1" já convida a perguntar de novo; reativa o parâmetro no fim, pra não vazar efeito colateral pra outros testes que usem o mesmo Grupo/paciente.

- **Pendência**: mesma de sempre - `device_bash` indisponível durante toda esta implementação, nada foi executado de fato, só `ast.parse` no ambiente de nuvem. Rodar `python test_aprovacao_configuravel.py` **e também `test_whatsapp_pergunta.py`/`test_whatsapp_identificacao.py`** (pra garantir que o campo novo, com seu default `True`, não mudou nada no comportamento coberto por esses testes já existentes) antes de subir pra produção. Testar visualmente: desativar o parâmetro em "Perguntas pendentes", perguntar algo sobre um alimento/medicamento cadastrado pelo chat web e pelo WhatsApp, e confirmar que a resposta chega direto, sem passar pela fila do médico - depois reativar e confirmar que volta a ficar pendente como antes.

### Correção (mesma rodada): "Internal Server Error" em produção logo após o login, por esquecimento na migração de banco

**Bug introduzido por mim**: ao adicionar as colunas novas `Grupo.aprovacao_perguntas_paciente` e `Usuario.aprovacao_perguntas_paciente` (seção anterior), esqueci de atualizar o `migrar_banco.py` - e este projeto NÃO usa Flask-Migrate (ver topo deste documento), então `db.create_all()` nunca adiciona coluna nova a uma tabela que já existe. Resultado: assim que essa mudança foi publicada (o processo de auto-commit deste computador sincroniza qualquer gravação em `C:\app\media\src` direto pro GitHub, e o Render redeploya a branch `dev` automaticamente), toda consulta a `usuarios` ou `grupos` em produção passou a falhar (essas duas tabelas são tocadas em praticamente toda página, incluindo o próprio login) - o Silvan reportou "Internal Server Error" em `dev.media.med.br` logo depois de logar.

**Correção**: adicionadas ao final do bloco `SQL` de `migrar_banco.py` as duas linhas que faltavam:
```sql
ALTER TABLE grupos ADD COLUMN IF NOT EXISTS aprovacao_perguntas_paciente BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS aprovacao_perguntas_paciente BOOLEAN NOT NULL DEFAULT TRUE;
```
Como esse script roda automaticamente em todo deploy (`.platform/hooks/predeploy/01_migrar_banco.sh`), bastou comitar o arquivo corrigido - o próprio auto-commit/redeploy do Render já aplica o `ALTER TABLE` faltante no próximo deploy, sem precisar de nenhuma ação manual no banco.

- **Pendência**: confirmar no painel do Render (Logs do serviço `media-dev`) que o deploy seguinte a este commit terminou com sucesso e que `dev.media.med.br` volta a carregar normalmente depois do login. Se, por algum motivo, o auto-deploy não disparar sozinho, um "Manual Deploy" no Render resolve. **Lição para próximas mudanças de schema**: sempre que um campo novo for adicionado a `app/models.py`, adicionar o `ALTER TABLE` correspondente em `migrar_banco.py` NA MESMA hora/commit - nunca depois.

### Ajuste (mesma rodada): o switch de aprovação foi movido pro portal de atendimento

O Silvan reparou que o switch "Exigir minha aprovação antes de responder o paciente" (seção anterior) tinha ficado na tela errada - perguntou "Não deveria ficar no portal?", referindo-se à tela "Portal de atendimento" (`/equipe/portal`, `app/templates/portal/atendimento.html`), não "Perguntas pendentes" (`/equipe/perguntas`). Confirmado que era pra MOVER (não duplicar nas duas telas).

- **`app/templates/medico/perguntas.html`**: card do switch removido - volta a ser exatamente o que era antes desta funcionalidade.
- **`app/templates/portal/atendimento.html`**: o mesmo card (switch Bootstrap `form-switch`) adicionado logo depois do botão "Atualizar perguntas", com um `<input type="hidden" name="origem" value="portal">` extra.
- **`app/routes_medico.py`**: `perguntas_pendentes()` não calcula mais `aprovacao_ativa` (nem passa pro template - o switch não está mais lá). `portal_atendimento()` passou a calcular e passar `aprovacao_ativa` (mesma leitura de `empresa_atual()`/`current_user` de antes). `perguntas_configuracao()` (a rota do POST) passou a ler o campo `origem` do formulário pra decidir pra onde redirecionar depois (`medico.portal_atendimento` quando `origem == "portal"`, senão `medico.perguntas_pendentes` - mantém a rota funcionando old-style se algo ainda postar sem o campo `origem`).

- **Pendência**: mesma de sempre - não executado (`device_bash` indisponível). Confirmar visualmente em `/equipe/portal` que o switch aparece e liga/desliga corretamente (o Silvan reportou inicialmente não ver o switch depois do deploy - possível lag de deploy/cache do navegador, não um bug de código; o arquivo local já estava correto quando conferido).

### Documento "Clara" (2026-09-14) - itens 6, 7 e 9 implementados ("Pode começar")

Depois do resumo dos 12 itens do documento "Clara" (ver seção acima), o Silvan autorizou implementar os três itens sinalizados como de baixo risco ("nenhuma delas desfaz nada que já existe"): item 7 (limite de tentativas de identificação), item 6 (fluxo formal de "número errado") e item 9 (reconhecimento de intenção de remarcação/cancelamento). Os itens que dependem de decisão de negócio (1, 2, 3/4, 8, 11) continuam em aberto - ver `analise_fluxo_clara_vs_atual.md`, entregue ao Silvan por fora do repositório.

**`app/models.py`** (`ConversaWhatsapp`): três colunas novas.
- `tentativas_identificacao` (Integer, default 0): conta falhas seguidas de identificação (CPF + data de nascimento que não bateram com nenhum cadastro) - **não** reseta por inatividade/expiração (`expirada()` continua só resetando `paciente_id`/`agendamento_id`/`cpf_pendente`/`aguardando_pergunta`, de propósito: o limite é uma proteção contra tentativa repetida de adivinhar dados de outra pessoa, não uma contagem por sessão). Zera de volta a 0 numa identificação bem-sucedida.
- `bloqueada` (Boolean, default False) + `motivo_bloqueio` (String, `"numero_errado"` ou `"tentativas_excedidas"`): trava a conversa por completo - `processar_mensagem` passa a responder sempre a mesma mensagem fixa (`MENSAGEM_CONVERSA_BLOQUEADA`), checado ANTES até da expiração por inatividade (o bloqueio não pode ser contornado só esperando a sessão expirar). **Não existe hoje uma tela para desbloquear** - por ora, só ajustando direto no banco; uma tela futura pra equipe ver/desbloquear conversas travadas é uma boa melhoria, ainda não pedida.
- Constante nova `ConversaWhatsapp.LIMITE_TENTATIVAS_IDENTIFICACAO = 3`.

**`app/whatsapp_conversa.py`** (`processar_mensagem` e funções auxiliares novas):
- Item 7: toda vez que `_localizar_paciente` não acha ninguém, incrementa `tentativas_identificacao`; ao chegar no limite, bloqueia (`motivo_bloqueio="tentativas_excedidas"`) e devolve `MENSAGEM_IDENTIFICACAO_BLOQUEADA` em vez do convite de sempre pra tentar de novo. Erro de FORMATO de CPF (antes mesmo de tentar localizar) não conta como tentativa - só um CPF+data que chegou a ser buscado e não bateu conta.
- Item 6: `_eh_numero_errado(texto_normalizado)` reconhece frases como "número errado"/"não conheço essa pessoa" (lista conservadora de frases específicas, não palavras soltas, pra evitar bloqueio por falso positivo) - checado em QUALQUER etapa da conversa, logo no início de `processar_mensagem`, antes até da lógica de identificação (a maioria dos casos reais acontece ANTES de identificar ninguém). Bloqueia (`motivo_bloqueio="numero_errado"`) e tenta achar, por aproximação dos últimos dígitos do telefone, qual `Paciente` cadastrado é o "dono" esperado desse número (`_paciente_por_telefone_aproximado`) só pra saber qual clínica avisar (`app.push_notificacoes.notificar_equipe_numero_errado`) - sem achar, o bloqueio acontece do mesmo jeito, só o aviso à equipe que fica sem destinatário certo (limitação conhecida: como a identificação é só por CPF/data de nascimento, nunca pelo número de WhatsApp, não há garantia de qual clínica é esse número quando isso acontece antes de identificar ninguém).
- Item 9: `_eh_pedido_reagendamento(texto_normalizado)` reconhece frases como "quero remarcar"/"não vou conseguir ir" - checado só depois de identificado e com exame em foco, antes do gatilho "trocar"/"1" (não precisa ter digitado "1" antes). Avisa a equipe (`app.push_notificacoes.notificar_equipe_reagendamento`) e devolve `MENSAGEM_REAGENDAMENTO_AVISADO` - **o sistema nunca confirma uma nova data por conta própria**, `agendamento_id` continua o mesmo, sem criar `PerguntaPendente`.
- `_normalizar_texto` (minúsculas + sem acento, via `unicodedata`) usado pelas duas detecções acima, pra reconhecer a frase mesmo com variação de acentuação/caixa.

**`app/push_notificacoes.py`**: duas funções novas, `notificar_equipe_numero_errado` e `notificar_equipe_reagendamento`, e um helper compartilhado `_usuarios_do_grupo_ou_dono(grupo_id, criado_por_id)` (mesma regra de endereçamento já usada em `_usuarios_para_notificar` pra pergunta sem exame - médicos com `perm_pacientes` no Grupo, ou o próprio dono numa conta solo). Mesmo padrão de canais (push + WhatsApp texto livre) de `notificar_equipe_nova_pergunta`. Não importam nada de `app.routes_paciente` (só recebem `grupo_id`/`criado_por_id` já resolvidos pelo chamador) - **cuidado**: `app.routes_paciente` já importa de `app.push_notificacoes`, então o caminho inverso criaria import circular.

**`migrar_banco.py`**: `ALTER TABLE conversas_whatsapp ADD COLUMN IF NOT EXISTS` pras três colunas novas, na mesma hora/commit desta mudança (lição da correção anterior desta rodada).

**Testes**: novo `test_whatsapp_clara_itens_6_7_9.py` - cobre os três itens (3 tentativas seguidas até bloquear no item 7; frase de "número errado" bloqueando já na primeira mensagem, com variação de caixa/acento, e uma mensagem comum NÃO bloqueando por engano; pedido de remarcação avisando a equipe sem mudar `agendamento_id` nem criar `PerguntaPendente`, e a conversa continuando normal depois).

- **Pendência**: mesma de sempre - `device_bash` continua indisponível na máquina do Silvan. Tentei, nesta rodada, instalar as dependências no ambiente de nuvem e rodar os testes de verdade lá (não contra o banco Postgres local de sempre, então não seria um substituto completo mesmo se tivesse funcionado) - a política de rede do ambiente de nuvem recusa `pypi.org` (`403 host_not_allowed`), então nem isso foi possível; só `ast.parse` (sintaxe) e revisão manual cuidadosa da lógica. Rodar `python test_whatsapp_clara_itens_6_7_9.py` **e também `test_whatsapp_identificacao.py`/`test_whatsapp_pergunta.py`** (garantir que nada quebrou) antes de subir pra produção. Testar visualmente pelo WhatsApp real: (1) errar CPF/data 3 vezes seguidas e confirmar que bloqueia na 3ª; (2) mandar "número errado" e confirmar que bloqueia e (se o telefone bater com algum paciente cadastrado) o médico recebe o aviso; (3) já identificado, pedir "quero remarcar" e confirmar que o médico recebe o aviso e o exame continua agendado como estava. **Sem tela pra desbloquear uma conversa travada** - por ora, só ajustando direto no banco (`UPDATE conversas_whatsapp SET bloqueada = false, motivo_bloqueio = NULL, tentativas_identificacao = 0 WHERE telefone = '...'`).

### "Conceito de conversa": a IA passa a receber o histórico recente da conversa como contexto

Pedido do Silvan (2026-09-14): "A IA deve entender que existe uma conversa em aberto com o paciente e entender todo o contexto do que ele escreve" - exemplo dado: "posso comer batata?" seguido de "e frita?" deveria ser entendido como "posso comer batata frita?", não como uma pergunta solta e incompreensível sozinha.

**Escopo**: só a consulta à IA (`app.ia_preparo.responder_com_ia`) ganhou esse contexto - a correspondência por palavra-chave (FAQ/alimento/medicamento, `app.faq_engine`) continua batendo só com o texto da mensagem atual, sem histórico. Não precisou mudar: como a IA já recebe TODOS os dados do preparo cadastrado de qualquer forma (`_formatar_contexto_preparo`), dar a ela também a pergunta anterior ("posso comer batata?") já basta pra ela mesma entender que "e frita?" é sobre "batata frita" e responder usando o dado já cadastrado - sem precisar ensinar a busca por palavra-chave a "resolver" pronomes/elipses, o que seria muito mais frágil.

- **`app/routes_paciente.py`**: função nova `_historico_recente_chat(paciente_id, exame_id, limite=4)` - busca as últimas perguntas (`ChatMensagem`) deste paciente sobre este mesmo exame, de QUALQUER canal (web ou WhatsApp - é a mesma conversa do ponto de vista do paciente), dentro de uma janela de recência (`JANELA_HISTORICO_CONVERSA_MINUTOS = 30`) - passado esse tempo, uma pergunta antiga não entra mais como contexto (evita misturar dúvidas de ocasiões bem diferentes). Devolve uma lista de tuplas `(pergunta, resposta)` em ordem cronológica (mais antiga primeiro); inclui a pergunta mesmo quando `resposta` ainda é `None` (pendente de aprovação do médico) - só saber o que foi perguntado antes já ajuda a entender uma continuação, não precisa ter uma resposta pronta pra isso.
- **`app/ia_preparo.py`**: `responder_com_ia`, `_tentar_provedor` e as três funções `_perguntar_claude`/`_perguntar_chatgpt`/`_perguntar_gemini` ganharam um parâmetro opcional `historico` (lista de tuplas, mesmo formato acima) - por padrão `None`, então qualquer chamador que não passar nada continua funcionando exatamente como antes (ex.: `routes_medico.testar_ia`, a tela de teste manual do médico, que não tem "conversa" nenhuma - continua sem histórico de propósito). Função nova `_formatar_historico_conversa(historico)` formata a lista como um bloco de texto simples ("Histórico recente desta conversa... - Paciente perguntou antes: ... / Resposta que foi dada: ..."), incluído dentro do MESMO texto que já era mandado pra cada provedor (não como turnos de mensagem "de verdade" na API - Claude/OpenAI/Gemini têm formatos de histórico multi-turno ligeiramente diferentes entre si, e cada chamada já é stateless/reconstruída do zero a cada pergunta de qualquer forma; um bloco de texto simples funciona igual nos 3 provedores, com uma mudança bem menor e mais fácil de revisar). `PROMPT_SISTEMA` ganhou uma regra nova instruindo a IA a usar esse histórico, quando presente, pra entender perguntas de acompanhamento.
- **`app/whatsapp_conversa.py`** (`_responder_pergunta`): passa `historico=_historico_recente_chat(paciente.id, exame.id)` pra `responder_com_ia`, mesmo padrão do lado web.
- **`app/routes_paciente.py`** (`chat()`): mesma coisa, `historico=_historico_recente_chat(paciente.id, exame_selecionado.id)`.

**Testes**: novo `test_conversa_contexto_ia.py` - testa `_formatar_historico_conversa` isoladamente (função pura, sem banco), `_historico_recente_chat` (filtragem por exame/janela de tempo, inclusão de pergunta ainda sem resposta, ordem cronológica) e, via `unittest.mock.patch`, que tanto `chat()` (web) quanto `_responder_pergunta` (WhatsApp) de fato passam pra `responder_com_ia` o histórico que existia imediatamente antes de cada pergunta - sem depender do banco estar "vazio" no início do teste (compara com o que `_historico_recente_chat` calcula na hora, em vez de fixar um valor esperado). A parte de WhatsApp usa um paciente NOVO criado no próprio teste (não o João) de propósito: o João, ao longo desta mesma suíte, acumula tanto mais de um agendamento ativo quanto perguntas nunca respondidas (`PerguntaPendente` "pendente" de outros arquivos de teste) - isso bloquearia toda mensagem nova por WhatsApp (`_tem_pergunta_pendente`) antes de chegar a chamar a IA.

- **Pendência**: mesma de sempre - não executado de verdade (`device_bash` indisponível, e a política de rede do ambiente de nuvem recusa instalar as dependências pra rodar contra SQLite, ver pendência da seção anterior). Rodar `python test_conversa_contexto_ia.py` **e também `test_whatsapp_pergunta.py`/`test_whatsapp_identificacao.py`/`test_testar_ia_smoke.py`** antes de subir pra produção. Testar visualmente com uma API key de IA configurada (ex.: `ANTHROPIC_API_KEY` no Render): perguntar "posso comer batata?" (ou algo parecido, sobre um alimento cadastrado que gere resposta da IA, não da FAQ/alimento pronto) e, na sequência, "e frita?" - confirmar que a segunda resposta já considera que a pergunta é sobre a mesma batata da pergunta anterior, sem o paciente precisar repetir o contexto.

### Gatilho "1" removido de novo por WhatsApp (pedido do Silvan, 2026-09-14)

Pedido: "Vamos tirar o digite 1 para fazer uma pergunta". Esse gatilho tinha sido introduzido em 2026-09-11 (ver seção "Passo 4" mais acima) exatamente pra resolver o problema de uma mensagem solta (uma saudação, por exemplo) virar pergunta nova e ser encaminhada pra equipe sem necessidade. O Silvan pediu explicitamente pra tirar essa barreira de volta - decisão consciente dele, não um descuido meu: **isso reabre deliberadamente aquele mesmo problema** (uma saudação como "oi" volta a virar uma `PerguntaPendente` encaminhada à equipe, em vez de só repetir o convite pra perguntar). Já avisei o Silvan desse tradeoff ao entregar esta mudança.

**`app/whatsapp_conversa.py`**: depois de identificado e com um exame em foco, qualquer texto (que não seja o comando "trocar", nem reconhecido como intenção de remarcação/número errado - itens 6 e 9 do documento "Clara", que continuam funcionando exatamente como antes, checados ANTES desta lógica) já é tratado direto como a pergunta em si, sem exigir digitar "1" antes.
- `_texto_pedir_pergunta()`: texto mudou de "Digite *1* para fazer uma pergunta sobre o preparo deste exame." pra "Pode escrever sua pergunta sobre o preparo deste exame."
- Constante `MENSAGEM_DIGITE_PERGUNTA` removida (não é mais usada).
- `processar_mensagem()`: removido o bloco que checava `conversa.aguardando_pergunta` pra decidir entre repetir o convite ou tratar o texto como pergunta - agora vai direto pra `_responder_pergunta(...)`.
- O campo `ConversaWhatsapp.aguardando_pergunta` **continua existindo no banco** (não precisou de migração pra tirar) só por compatibilidade com dados antigos - não é mais lido nem escrito por este módulo, exceto uma linha inofensiva que continua resetando ele pra `False` no bloco de expiração de sessão (deixada de propósito, sem efeito prático nenhum).
- Docstring do módulo atualizada explicando a remoção e o tradeoff reaberto.

**Testes**: os três arquivos que dependiam do gatilho antigo foram atualizados pra refletir o comportamento novo:
- `test_whatsapp_identificacao.py`: os cenários que testavam o gatilho em si (mensagem solta "Oi" NÃO devendo criar pergunta, "1" ativando o modo de aguardar) foram substituídos por um cenário que confirma o tradeoff reaberto de propósito - "Oi", sozinho, agora cria uma `PerguntaPendente` de verdade (encaminhada pra equipe), e o teste documenta isso como esperado, não como bug. As asserções que checavam o texto "Digite *1*" no convite passaram a checar "Pode escrever sua pergunta".
- `test_whatsapp_pergunta.py`: removidas as chamadas `processar_mensagem(telefone, "1")` que antecediam cada pergunta de teste (não fazem mais sentido - "1" seria tratado como uma pergunta literal, não como gatilho) e a asserção que checava o convite "Digite *1*" depois de responder.
- `test_conversa_contexto_ia.py` (seção 3b, WhatsApp): mesma limpeza - removidas as chamadas de "1" antes de cada pergunta de teste, e a asserção do convite inicial atualizada pra "Pode escrever sua pergunta".

- **Pendência**: mesma de sempre - não executado de verdade (`device_bash` indisponível a sessão toda, e a política de rede do ambiente de nuvem recusa `pypi.org`, ver pendências anteriores) - só `ast.parse` (sintaxe) e revisão manual cuidadosa. Rodar os três arquivos de teste atualizados (`test_whatsapp_identificacao.py`, `test_whatsapp_pergunta.py`, `test_conversa_contexto_ia.py`) **e também `test_whatsapp_clara_itens_6_7_9.py`** (os itens 6/9 dependem da mesma função `processar_mensagem`, embora a lógica deles seja checada antes e não tenha sido tocada) antes de subir pra produção. Testar visualmente pelo WhatsApp real: mandar uma saudação solta ("oi") depois de identificado e confirmar - com atenção - que ela agora chega na fila de "Perguntas pendentes" da equipe (comportamento esperado com esta mudança, não um bug a corrigir sem avisar o Silvan primeiro).

### Rede de segurança contra "recusa disfarçada de resposta" da IA (caso real, 2026-09-14)

O Silvan reportou (com print de uma conversa real) que perguntou "Quanto tempo tenho que chegar com antecedência?" - informação que não existe em nenhum campo estruturado do preparo cadastrado - e a IA respondeu direto ao paciente com uma frase de recusa em português corrido ("Não há informações específicas... Recomendo confirmar essa informação com a secretaria ou diretamente com a clínica...") em vez de encaminhar a pergunta pro médico.

**Causa**: `PROMPT_SISTEMA` (app/ia_preparo.py) já instrui a IA a responder EXATAMENTE com o marcador `NAO_SEI_ENCAMINHAR` quando não tem informação útil - é esse marcador que faz `responder_com_ia` devolver `"final": None`, o que faz a pergunta cair pra correspondência por palavra-chave e, por fim, pra fila do médico (ver `app.routes_paciente.chat`/`app.whatsapp_conversa._responder_pergunta`). Só que o modelo, nesta pergunta, não usou o marcador - escreveu a própria recusa em texto livre. Como o texto não era literalmente o marcador, o sistema tratou como uma resposta válida (com conteúdo real) e mandou direto pro paciente. Isso é uma falha do MODELO em seguir a instrução do prompt, não do código - e é não-determinística (às vezes ele usa o marcador do jeito pedido, às vezes prefere formular a própria recusa) - então só ajustar o texto do prompt não garante que não volte a acontecer.

**Correção**: rede de segurança adicional, no código (não depende do modelo "lembrar" de usar o marcador). `app/ia_preparo.py`:
- Função nova `_eh_recusa_generica_disfarcada(texto)`: reconhece o padrão "declaração de não ter a informação" (`_PADROES_SEM_INFORMACAO` - "não há informação", "não tenho essa informação", "não consta", "não está especificado/cadastrado" etc., com/sem acento) **combinado com** "recomendação de falar com alguém da clínica" (`_PADROES_ENCAMINHA_PARA_CLINICA` - "confirme/verifique/fale/consulte... a secretaria/clínica/equipe/recepção"). Exige as DUAS partes na mesma resposta, de propósito - conservador pra não descartar por engano uma resposta de verdade que só cita a secretaria de passagem (ex.: "o jejum é de 8h; qualquer dúvida, fale com a secretaria" continua sendo tratada como resposta válida, não como recusa).
- `_perguntar_claude`/`_perguntar_chatgpt`/`_perguntar_gemini`: a checagem que já existia (`if not texto or MARCADOR_NAO_SEI in texto`) ganhou mais uma condição (`or _eh_recusa_generica_disfarcada(texto)`) - qualquer uma das três faz a função devolver `None` pra aquele provedor, entrando no mesmo caminho de "IA não respondeu" de sempre (reserva automática, ou a pergunta segue pro fluxo de sempre sem essa IA).
- Docstring do módulo e de `responder_com_ia` atualizadas explicando o caso real e a nova checagem.

**Testes**: novo `test_ia_recusa_disfarcada.py` - testa `_eh_recusa_generica_disfarcada` isoladamente (função pura de texto, sem banco nem app_context nem chamada de IA nenhuma): o caso real que motivou a correção, variações de acentuação/caixa, e (importante) casos que NÃO devem disparar - uma resposta de verdade que só cita a secretaria de passagem, uma resposta comum sem nenhuma recusa, e o caso do medicamento não cadastrado com orientação genérica (regra própria do `PROMPT_SISTEMA` - essa resposta é válida e deve continuar indo pra aprovação do médico como uma resposta normal, não pelo caminho de "sem resposta").

- **Pendência**: mesma de sempre - `device_bash` indisponível a sessão toda, PyPI bloqueado no ambiente de nuvem (ver pendências anteriores) - validado só por `ast.parse` e, no caso da nova função, testando a lógica do regex isoladamente fora do Flask (sem API key de IA configurada neste ambiente, não dá pra testar a integração de ponta a ponta com uma IA de verdade). Rodar `python test_ia_recusa_disfarcada.py` antes de subir pra produção. Testar visualmente com uma API key de IA configurada: reproduzir a pergunta original ("quanto tempo de antecedência...", ou qualquer outra fora do que está cadastrado) e confirmar que agora vira uma `PerguntaPendente` encaminhada pro médico, em vez de responder direto ao paciente com uma recusa. Vale considerar também reforçar o próprio `PROMPT_SISTEMA` pra reduzir a frequência desse comportamento na origem (não é garantia, mas ajuda) - não fiz essa parte agora, só a rede de segurança no código, que é determinística.

### Encerramento automático do chat por inatividade removido (pedido do Silvan, 2026-09-24)

Pedido: "Vamos retirar o encerramento automático do chat no WhatsApp". Esse job (ver seção "Encerramento automático por inatividade" acima, 2026-09-12) rodava em segundo plano e, depois de 5 minutos sem nenhuma mensagem nova em qualquer etapa da conversa (aguardando CPF, data de nascimento, ou já identificada), mandava um aviso ao paciente e APAGAVA o registro de `ConversaWhatsapp`. O Silvan pediu pra tirar isso - removido por completo, não só desativado.

**Removido**:
- `app/whatsapp_encerramento.py` - arquivo excluído (era só esse job: a thread em segundo plano, `_encerrar_conversas_vencidas`, `MENSAGEM_CONVERSA_ENCERRADA`, `iniciar_encerramento_automatico`).
- `app/__init__.py` (`create_app`) - removida a chamada `iniciar_encerramento_automatico(app)` (e o import correspondente) que iniciava a thread a cada processo novo.
- `app/models.py` (`ConversaWhatsapp`) - removidos `MINUTOS_INATIVIDADE_ENCERRAR` e `pronta_para_encerrar()` (só existiam para esse job).
- `test_whatsapp_encerramento_automatico.py` - arquivo excluído (testava só esse job, que não existe mais).
- Docstrings de `app/whatsapp_conversa.py` e do trecho correspondente em `app/models.py` atualizadas explicando a remoção.

**O que continua**: a expiração PASSIVA de sempre (`ConversaWhatsapp.expirada()`/`MINUTOS_EXPIRACAO`, 4h) - se o paciente ficar mais de 4h sem mandar mensagem, a identificação (CPF/data de nascimento/exame em foco) é resetada em silêncio na PRÓXIMA mensagem que chegar, sem avisar nada e sem apagar o registro antes disso. Nenhum aviso proativo é mais mandado, e a conversa não é mais apagada por inatividade - ela só fica "parada" no banco indefinidamente até uma nova mensagem chegar (ou até uma limpeza manual, se algum dia for necessária).

**Não precisou de migração de banco** - a mudança só remove código/constante, não toca em nenhuma coluna (`atualizado_em`, usado por `expirada()`, já existia e continua sendo usado do mesmo jeito).

- **Pendência**: mesma de sempre - não executado de verdade (`device_bash` indisponível, PyPI bloqueado no ambiente de nuvem) - validado só por `ast.parse` e revisão manual. Rodar a suíte de testes (principalmente `test_whatsapp_identificacao.py`, que usa `MINUTOS_EXPIRACAO` pra testar a expiração passiva, e confirmar que continua passando sem depender de nada do encerramento automático) antes de subir pra produção. Vale considerar, no futuro, alguma rotina de limpeza manual/periódica de conversas muito antigas no banco (`ConversaWhatsapp`), já que agora nada mais apaga essas linhas automaticamente - não pedido agora, só um ponto de atenção.

### Validação mínima de "isso parece um texto de verdade" por WhatsApp (caso real, 2026-09-24)

O Silvan reportou (com print de uma conversa real) que mandou ":(&;" por engano de digitação - não era uma pergunta nenhuma - e isso virou uma `PerguntaPendente` encaminhada pra equipe, do mesmo jeito que qualquer texto vira desde a remoção do gatilho "1" (ver seção "Gatilho '1' removido de novo", 2026-09-14). Pedido: validar a mensagem antes de tratar como pergunta, aceitando erro de ortografia mas exigindo um mínimo de sentido.

**Escopo deliberadamente limitado** - isso NÃO é uma correção ortográfica nem tenta julgar se a pergunta "faz sentido de verdade" em português; só filtra o caso mais óbvio (mensagem que não tem quase nenhuma letra: símbolo solto, emoji solto, número colado, pontuação repetida). Erro de digitação/ortografia normal dentro de palavras de verdade continua passando direto sem problema. E, importante, isso **não desfaz** o tradeoff aceito em 2026-09-14: uma saudação de verdade como "oi" tem "cara de texto" o suficiente pra passar por essa checagem, e continua virando pergunta encaminhada pra equipe - essa mudança só resolve o caso mais extremo (mensagem que nem chega a ser texto).

**`app/whatsapp_conversa.py`**:
- Função nova `_eh_mensagem_sem_sentido_minimo(texto_normalizado)`: recebe o texto já passado por `_normalizar_texto` (minúsculas, sem acento) e devolve `True` quando (a) não tem nenhuma sequência de 2+ letras (nem uma "palavra" mínima, tipo "oi"/"ok"), OU (b) menos da metade dos caracteres (sem espaço) da mensagem são letras - cobre número colado, emoji solto, pontuação repetida etc., sem exigir nenhuma lista de palavras-proibidas nem dicionário.
- `processar_mensagem()`: a checagem nova entra depois do "mensagem vazia" e antes do catch-all que trata qualquer texto como pergunta - quando bate, devolve `MENSAGEM_MENSAGEM_SEM_SENTIDO` ("Não consegui entender essa mensagem. Pode escrever sua pergunta sobre o preparo deste exame?") **sem criar `PerguntaPendente`/`ChatMensagem` nenhum e sem notificar a equipe** - a conversa continua exatamente como estava (mesmo paciente/exame em foco), só pede pra reescrever.
- Docstring do módulo atualizada explicando a mitigação e seu escopo limitado (deixando claro que NÃO resolve o tradeoff de 2026-09-14 por completo).

**Testes**: novo `test_whatsapp_mensagem_sem_sentido.py` - parte 1 testa `_eh_mensagem_sem_sentido_minimo` isoladamente (função pura de texto, sem banco): o caso real (":(&;"), pontuação repetida, emoji solto, número colado, uma letra só, contra casos que devem continuar passando (saudação "oi", risada "kkkk", pergunta de verdade com erro de digitação/abreviação comum, emoji + palavra de verdade). Parte 2 usa `processar_mensagem` de verdade (com banco, paciente João do seed.py) pra confirmar que a mensagem sem sentido não cria `PerguntaPendente` nem `ChatMensagem`, e que uma pergunta de verdade em seguida, na mesma conversa, continua funcionando normalmente.

- **Pendência**: mesma de sempre - `device_bash` voltou a funcionar nesta sessão (esteve indisponível a sessão toda até a mudança anterior), mas o `pip install` continua bloqueado tanto no ambiente de nuvem quanto na máquina do Silvan (mesma política de rede, `403 Forbidden`) - sem Flask instalado em nenhum dos dois lugares, não foi possível rodar a suíte de testes de ponta a ponta. Validado por `ast.parse` e, mais importante, executando a lógica de `_eh_mensagem_sem_sentido_minimo`/`_normalizar_texto` isoladamente (extraídas do próprio arquivo, fora do Flask) contra os mesmos casos do teste novo - todos bateram o esperado. Rodar `python test_whatsapp_mensagem_sem_sentido.py` (e a suíte completa) antes de subir pra produção. Testar visualmente pelo WhatsApp real: mandar algo tipo ":(&;" ou "???" depois de identificado e confirmar que recebe o pedido pra reescrever, sem gerar nenhuma pergunta pendente pra equipe.

### Validação mínima ganhou mais uma checagem: teclado travado/preso (mesmo dia, 2026-09-24)

Logo depois da correção acima, o Silvan perguntou: "E se o paciente digitar algo tipo eeeeeeeeeeee de um teclado preso, por exemplo. Ele vai aceitar?" - conferindo a lógica que tinha acabado de entrar, a resposta era SIM, aceitava: `_eh_mensagem_sem_sentido_minimo` só olhava pra proporção de letras vs. símbolos, e "eeeeeeeeeeee" é só letras (a mesma letra 12 vezes), então passava como se fosse um texto de verdade.

**Correção**: `_eh_mensagem_sem_sentido_minimo` (`app/whatsapp_conversa.py`) ganhou mais uma condição - além da proporção de letras de antes, agora também checa se UMA letra sozinha responde por quase todas as letras da mensagem (`_PROPORCAO_MAXIMA_UMA_SO_LETRA = 0.6`, só a partir de `_MINIMO_LETRAS_PARA_CHECAR_REPETICAO = 4` letras, pra não pegar à toa uma palavra curta de verdade com letra repetida, tipo "certo"/"carro"). Usa `collections.Counter` pra contar quantas vezes cada letra aparece.

**Efeito colateral aceito** (documentado na docstring e nos testes): isso também passou a cobrir qualquer sequência de UMA letra só repetida, não só o teclado travado em si - "kkkk"/"aaaaa" isolados (sem mais nenhuma outra letra na mensagem) agora também são tratados como sem sentido, mudando o que a versão anterior desta função aceitava (a primeira versão, de mais cedo neste mesmo dia, tratava "kkkk" como uma "palavra" válida). Uma risada com duas letras alternadas ("hahaha") continua passando normalmente, por ter variedade de letras.

**Testes**: `test_whatsapp_mensagem_sem_sentido.py` atualizado - novos casos pro teclado travado (`"eeeeeeeeeeee"`, `"aaaaaaa"`, inclusive via `processar_mensagem` de verdade) e pra letra repetida em geral (`"kkkk"` mudou de "não é sem sentido" pra "é sem sentido"), e casos negativos novos confirmando que "hahaha" (duas letras) e "carro" (letra repetida mas com variedade) continuam passando normalmente.

- **Pendência**: mesma de sempre - `pip install` continua bloqueado (ambiente de nuvem e máquina do Silvan) - validado por `ast.parse` e pela lógica extraída e testada isoladamente fora do Flask (mesmos casos do teste, todos bateram o esperado). Rodar `python test_whatsapp_mensagem_sem_sentido.py` (e a suíte completa) antes de subir pra produção.

### Perguntas independentes com uma já pendente (mesmo dia, 2026-09-24)

O Silvan reportou (com print de uma conversa real) que mandou "Ok" e depois "Hahaha" enquanto uma pergunta anterior ainda não tinha resposta da equipe, e recebeu "Sua pergunta ainda está sendo respondida" pras duas - mesmo sendo mensagens diferentes, não uma tentativa de repetir a pergunta pendente. Pedido: "Pode permitir fazer mais de uma pergunta independente se o paciente tem pergunta pendente de resposta".

**Causa**: `_tem_pergunta_pendente`, checado no início do trecho de "pergunta livre" em `processar_mensagem`, bloqueava QUALQUER mensagem nova - inclusive uma pergunta de verdade, sobre outro assunto - enquanto uma pergunta anterior não tinha resposta. Só mostrava o aviso de espera, repetido pra cada mensagem nova, até a pendência anterior ser resolvida pela equipe. O chat pela área web (`app.routes_paciente.chat`) nunca teve esse bloqueio - sempre permitiu perguntas novas com outras ainda pendentes.

**Correção**: `app/whatsapp_conversa.py` - removido o bloqueio (o bloco `if _tem_pergunta_pendente(paciente): ... return MENSAGEM_AGUARDANDO_RESPOSTA` que existia logo no início do trecho de pergunta livre, antes até dos checks de "trocar"/remarcação/mensagem vazia/sem sentido). Agora uma pergunta nova, mesmo com outra ainda pendente, passa pelo fluxo normal e cria sua PRÓPRIA `PerguntaPendente` independente - alinhando o comportamento do WhatsApp com o que o chat web já tinha. `_tem_pergunta_pendente` continua existindo, mas só pra decidir qual mensagem de complemento mostrar depois de responder (`MENSAGEM_AGUARDANDO_RESPOSTA` em vez do convite de sempre, quando ainda sobra alguma pendência - a que acabou de ser criada, ou uma anterior).

**Efeito colateral aceito**: "Trocar de exame" e o reconhecimento de intenção de remarcação/número errado (documento "Clara") também deixam de ficar bloqueados por uma pergunta pendente, como consequência direta de remover esse bloqueio - eram checados depois dele no código. Não foi pedido especificamente, mas é consistente com a mudança (nenhuma razão pra continuar bloqueando essas ações só porque existe uma pergunta de preparo pendente sem relação com elas).

**Testes**: novo `test_whatsapp_perguntas_independentes.py` - confirma que uma 2ª pergunta, com a 1ª ainda pendente, é encaminhada normalmente (não devolve o aviso genérico no lugar da resposta) e cria sua própria `PerguntaPendente`/`ChatMensagem` distinta da primeira; confirma também que um pedido de remarcação funciona normalmente com pendências em aberto. `test_whatsapp_pergunta.py` (seção que antes testava o bloqueio) e os comentários em `test_conversa_contexto_ia.py` (que explicavam por que usar um paciente novo em vez do João) foram atualizados pra refletir o comportamento novo.

- **Pendência**: mesma de sempre - `pip install` continua bloqueado (ambiente de nuvem e máquina do Silvan), sem Flask instalado em nenhum dos dois - validado só por `ast.parse` e revisão manual cuidadosa (a lógica desta mudança depende de banco/Flask de ponta a ponta, não é uma função pura isolável como as correções anteriores do dia). Rodar `python test_whatsapp_perguntas_independentes.py` **e também `test_whatsapp_pergunta.py`/`test_conversa_contexto_ia.py`** antes de subir pra produção. Testar visualmente pelo WhatsApp real: mandar duas perguntas diferentes em seguida, sem esperar a primeira ser respondida pela equipe, e confirmar que as duas aparecem em "Perguntas pendentes" pro médico responder separadamente.

### Julgamento de "isso faz sentido?" pela própria IA, além das regras fixas (mesmo dia, 2026-09-24)

Depois das correções acima (todas por regras fixas/regex), o Silvan perguntou: "vc não consegue ter uma inteligencia para saber se alguma pergunta faz sentido ao invés de só utilizar regras fixas como por exemplo caracteres especiais ou sequência da mesma letra?" - ou seja, usar julgamento de IA em vez de (ou além de) regex pra decidir se uma mensagem faz sentido. Apresentadas três opções (só IA, só regex, ou híbrido), o Silvan escolheu o **híbrido**: manter a checagem por regras fixas de sempre (grátis, instantânea, pega os casos óbvios) e usar IA só pra julgar os casos que passam por ela mas ainda podem ser sem sentido (ex.: palavras reais em ordem sem sentido - a checagem por regras fixas não pega isso, só olha proporção/repetição de caracteres, nunca o significado).

**Decisão de custo**: em vez de fazer uma chamada de API SÓ pra julgar sentido (o que dobraria o custo de toda pergunta que passa da checagem por regras fixas), esse julgamento "carona" na MESMA chamada que já ia ser feita pra tentar responder a pergunta (ver `app.ia_preparo.responder_com_ia`, chamado por `_responder_pergunta` quando nada bate com FAQ/alimento/medicamento). Ou seja: zero chamadas extras de IA, zero custo adicional - só uma instrução nova no mesmo prompt de sempre, e um marcador novo pra reconhecer na resposta.

**`app/ia_preparo.py`**:
- Marcador novo `MARCADOR_SEM_SENTIDO = "SEM_SENTIDO_ENCAMINHAR"` - paralelo ao já existente `MARCADOR_NAO_SEI` (`NAO_SEI_ENCAMINHAR`), mas com significado diferente: `NAO_SEI_ENCAMINHAR` é "entendi a pergunta, mas não tenho informação pra responder"; `SEM_SENTIDO_ENCAMINHAR` é "isso nem é uma pergunta/comentário que eu consiga entender".
- `PROMPT_SISTEMA` ganhou uma regra nova explicando a diferença entre os dois marcadores e pedindo cautela: na dúvida entre os dois, ou entre usar `SEM_SENTIDO_ENCAMINHAR` e simplesmente responder, a instrução pede pra preferir responder normalmente ou usar `NAO_SEI_ENCAMINHAR` - evitando marcar como "sem sentido" um texto que dá pra entender, mesmo mal escrito (mesmo espírito conservador da rede de segurança contra "recusa disfarçada", ver seção de 2026-09-14 acima).
- `_perguntar_claude`/`_perguntar_chatgpt`/`_perguntar_gemini`: agora devolvem uma TRIPLA `(texto_ou_None, chamada_ou_None, sem_sentido_bool)` em vez de uma dupla - reconhecem o `MARCADOR_SEM_SENTIDO` do mesmo jeito que já reconheciam `MARCADOR_NAO_SEI` (verificação de texto, sem chamada de API extra), mas sinalizando `sem_sentido=True` nesse caso específico (`MARCADOR_NAO_SEI` e a recusa disfarçada continuam sinalizando `sem_sentido=False`, mesmo também devolvendo texto=None - são coisas diferentes).
- `_tentar_provedor`: agora devolve uma QUÁDRUPLA `(texto, chamada, tentou_bool, sem_sentido_bool)`.
- `responder_com_ia`: o dicionário devolvido ganhou uma chave nova, `"sem_sentido"` - `True` só quando `"final"` veio `None` E TODAS as IAs que de fato responderam a esta pergunta (pelo menos uma) sinalizaram sem sentido. Conservador de propósito, mesmo espírito do "reforço mútuo" que já existia: se uma IA achou sem sentido mas a outra respondeu normalmente, a resposta normal é usada (`"final"` não fica `None`) e `"sem_sentido"` fica `False` - só marca como sem sentido quando não sobrou nenhuma resposta de verdade E não há discordância sobre o motivo. Quando nenhuma IA está configurada (ou nenhuma respondeu de verdade, só falha de chamada), `"sem_sentido"` também é `False` - nesse caso o sistema continua dependendo só da checagem por regras fixas, como sempre.

**`app/whatsapp_conversa.py`**:
- `_responder_pergunta`: agora devolve uma TRIPLA `(texto, PerguntaPendente_ou_None, eh_sem_sentido)` em vez de uma dupla. Quando `responder_com_ia` sinaliza `"sem_sentido": True`, a função devolve `MENSAGEM_MENSAGEM_SEM_SENTIDO` (o MESMO aviso da checagem por regras fixas) direto, com `eh_sem_sentido=True` - SEM criar `PerguntaPendente` nem `ChatMensagem`, igual à checagem por regras fixas.
- `processar_mensagem`: ao desempacotar a tripla nova, quando `eh_sem_sentido` é `True`, devolve só o aviso puro (sem colar o convite de "pode escrever sua próxima pergunta" - não faz sentido pedir pra reescrever E já convidar a perguntar de novo na mesma resposta).
- Docstrings do módulo e da função atualizadas explicando a camada híbrida.

**Testes**: `test_ia_sem_sentido.py` (novo) - testa a detecção do `MARCADOR_SEM_SENTIDO` dentro de `_perguntar_claude`/`_perguntar_chatgpt` com um `cliente` fake mínimo (sem nenhuma biblioteca de IA de verdade, já que não há API key configurada neste ambiente), confirmando também que `MARCADOR_NAO_SEI` continua sinalizando `sem_sentido=False` (os dois marcadores não se confundem); e testa a AGREGAÇÃO em `responder_com_ia` mockando `_tentar_provedor` diretamente (`unittest.mock.patch`) em 4 cenários: as duas IAs concordando em sem sentido, uma discordando (resposta de verdade prevalece), nenhuma IA configurada, e a reserva automática respondendo sem sentido depois das duas escolhidas falharem de verdade. `test_whatsapp_mensagem_sem_sentido.py` ganhou uma "Parte 3" mockando `app.whatsapp_conversa.responder_com_ia` direto (mesmo padrão já usado em `test_whatsapp_pergunta.py`) pra confirmar que o sinal da IA devolve o mesmo aviso, sem `PerguntaPendente`/`ChatMensagem` e sem o convite de próxima pergunta - e que uma resposta normal da IA (`sem_sentido=False`) continua funcionando como antes.

- **Pendência**: nesta sessão o `Flask` (só o pacote base) apareceu instalado no ambiente de nuvem por conta própria (não estava nas sessões anteriores) - mas `flask_sqlalchemy`, `flask_login` e as libs de IA (`anthropic`/`openai`/`google-genai`) continuam faltando, e o `pip install` continua bloqueado pela mesma política de rede (`403`/sem distribuição encontrada) tanto no ambiente de nuvem quanto na máquina do Silvan (`device_bash`, testado de novo agora) - ainda não é possível rodar a suíte com `app.app_context()`/banco de verdade em lugar nenhum. Validado só por `ast.parse` (sintaxe, nos dois arquivos principais e nos dois arquivos de teste) e revisão manual cuidadosa das quatro assinaturas de função que mudaram de tupla pra tupla maior (`_perguntar_*`, `_tentar_provedor`, `_responder_pergunta` e o desempacotamento em `processar_mensagem`) - com atenção especial a não confundir os dois marcadores (`MARCADOR_NAO_SEI` vs. `MARCADOR_SEM_SENTIDO`) em nenhum ponto do código. Rodar `python test_ia_sem_sentido.py` e `python test_whatsapp_mensagem_sem_sentido.py` (mais a suíte completa, já que a assinatura de `_responder_pergunta` mudou de dupla pra tripla) antes de subir pra produção. Testar visualmente com uma API key de IA configurada: mandar uma pergunta com palavras reais mas sem nenhum sentido coerente (ex.: "mesa amanhã vidro comprimido depois") depois de identificado, e confirmar que recebe o aviso de "não consegui entender", sem gerar `PerguntaPendente` pra equipe - e, por outro lado, que uma pergunta de verdade mal escrita continua sendo encaminhada normalmente (não pode começar a marcar sentença legítima como sem sentido).

### Conversa social (saudação/despedida/agradecimento) não é mais tratada como pergunta (mesmo dia, 2026-09-24)

Pedido do Silvan: "Palavras de cumprimento como: obrigado, oi, tchau, bom dia, boa tarde, boa noite, olá devem ser apenas consideradas como conversa e não pergunta". Desde a remoção do gatilho "1" (2026-09-14), uma saudação de verdade como "oi" TEM "cara de texto" o suficiente pra passar pela checagem de sem sentido (`_eh_mensagem_sem_sentido_minimo`) - isso era um tradeoff aceito explicitamente naquela época (ver seção "Gatilho '1' removido de novo" acima: "uma saudação de verdade como 'oi' continua virando pergunta encaminhada à equipe").

**Correção**: `app/whatsapp_conversa.py` ganhou `_eh_apenas_conversa_social(texto_normalizado)` - reconhece quando a mensagem inteira é composta só de saudação ("oi"/"olá"/"bom dia"/"boa tarde"/"boa noite"), despedida ("tchau") ou agradecimento ("obrigado"/"obrigada"), sem mais nenhuma palavra sobrando. Quando bate, `processar_mensagem` devolve uma resposta simpática (`_resposta_conversa_social` escolhe entre `MENSAGEM_SAUDACAO_SOCIAL`/`MENSAGEM_DESPEDIDA_SOCIAL`/`MENSAGEM_AGRADECIMENTO_SOCIAL` - despedida tem prioridade sobre agradecimento, que tem prioridade sobre saudação, quando a mensagem combina mais de uma categoria, ex.: "Obrigado, tchau!") em vez de encaminhar como pergunta - sem criar `PerguntaPendente` nem `ChatMensagem`, mesmo tratamento das checagens de sem sentido já existentes.

**Escopo deliberadamente conservador**: a checagem entra em ação só quando a mensagem é SÓ isso - "Oi, posso comer batata?" continua sendo tratada como pergunta normalmente (a saudação no início não desvia o fluxo), e variações que não estão na lista exata pedida ("muito obrigado", "e aí", "falou") também continuam indo pro fluxo de pergunta de sempre - não tentei adivinhar uma lista maior de saudações sem confirmar com o Silvan primeiro.

**Testes**: novo `test_whatsapp_conversa_social.py` - parte 1 testa `_eh_apenas_conversa_social`/`_resposta_conversa_social` isoladamente (função pura, sem banco): cada palavra/expressão pedida, combinações entre elas, e casos que NÃO devem disparar (saudação + pergunta de verdade na mesma mensagem, pergunta sem nenhuma saudação, mensagem sem sentido). Parte 2 usa `processar_mensagem` de verdade (paciente João do seed.py) pra confirmar que a saudação não cria `PerguntaPendente`/`ChatMensagem`, que uma pergunta de verdade depois continua funcionando normalmente na mesma conversa, e que "Oi, posso comer amendoim...?" (saudação + pergunta de verdade juntas) é tratada como pergunta, criando sua `PerguntaPendente` normalmente.

- **Pendência**: mesma de sempre - `pip install`/`apt-get install` continuam bloqueados (testei de novo agora, inclusive via `apt-get` no ambiente de nuvem - mesmo erro 403 do proxy) - validado só por `ast.parse` e revisão manual cuidadosa. Rodar `python test_whatsapp_conversa_social.py` (e a suíte completa) antes de subir pra produção. Testar visualmente pelo WhatsApp real: mandar "oi" depois de identificado e confirmar que recebe a resposta simpática, sem aparecer em "Perguntas pendentes" pra equipe.

**Pedido relacionado - decidido, NÃO implementado por regex (mesmo dia)**: no mesmo pedido, o Silvan também pediu "se pelo menos duas palavras não existirem na frase, dê erro" - ou seja, marcar como sem sentido quando 2+ palavras da mensagem não existem como palavras reais em português. Investiguei viabilidade e não há nenhum dicionário/verificador ortográfico de português disponível neste ambiente de nuvem nem na máquina do Silvan (`hunspell-pt-br`/`aspell`/bibliotecas como `pyenchant` - tentei instalar via `pip` e via `apt-get` nos dois lugares, ambos bloqueados pela mesma política de rede, erro 403). Sem um dicionário de verdade, a alternativa seria uma heurística (ex.: palavra sem nenhuma vogal, ou com sequência muito longa de consoantes, "provavelmente não é uma palavra real") - mas isso tem um risco real de falso positivo em abreviações comuns de paciente já testadas e aceitas neste projeto (ex.: "vc", "pq", "tb" não têm vogal) - se duas dessas aparecerem juntas numa pergunta de verdade (ex.: "pq vc disse que não posso comer?"), a heurística marcaria como sem sentido por engano, bloqueando uma pergunta real.

Apresentadas as opções (não implementar / implementar a heurística arriscada / outra abordagem), o Silvan não teve preferência - segui a recomendação e **não implementei essa checagem por regex**: o julgamento por IA já implementado na seção anterior (`MARCADOR_SEM_SENTIDO`/`responder_com_ia`) cobre boa parte do mesmo problema - "palavras reais em ordem sem sentido" - sem o risco de bloquear uma abreviação comum por engano, e só depende de haver pelo menos uma IA de chat configurada. Se um dia surgir uma forma segura de checar palavras reais em português neste ambiente (ex.: alguém instalar manualmente um dicionário `hunspell-pt-br` no servidor, fora do fluxo automático de deploy), vale reconsiderar.

### Checagem por dicionário de português para "duas ou mais palavras desconhecidas" (mesmo dia, 2026-09-24)

Depois de decidir não implementar essa checagem por regex/heurística (ver seção anterior - risco de falso positivo em abreviação comum), o Silvan perguntou como adicionar um dicionário de português. Como não existe dicionário de sistema disponível neste projeto (nem `hunspell-pt-br` nem `enchant` conseguem ser instalados via rede, nem no ambiente de desenvolvimento nem na máquina do Silvan - ver seção anterior), a solução foi usar um pacote Python que já vem com o dicionário embutido nos próprios dados do pacote: **`pyspellchecker`** (`import spellchecker`). Diferente de `hunspell`/`enchant`, não depende de nenhuma lib de sistema - só do `pip install`, que roda normalmente no deploy do Render (ambiente com internet completa, diferente das sessões de desenvolvimento).

**`requirements.txt`**: adicionada a linha `pyspellchecker>=0.8`, com comentário explicando que é opcional na prática (ver abaixo).

**`app/whatsapp_conversa.py`**:
- `_obter_verificador_ortografico()`: constrói (uma vez por processo) e devolve o `SpellChecker(language="pt")`, ou `None` se o pacote não estiver instalado/disponível ainda, ou se qualquer erro acontecer ao carregar - registra um aviso no log (`current_app.logger.warning`) na primeira vez que isso acontece, mas NUNCA derruba o chat do paciente por causa disso (mesmo espírito de segurança já usado com a IA, ver app/ia_preparo.py).
- `_eh_mensagem_com_muitas_palavras_desconhecidas(texto_original)`: separa as palavras de 3+ letras da mensagem (usa o texto ORIGINAL, com acento - não o `_normalizar_texto`, que tira acento e faria palavra de verdade acentuada parecer desconhecida por engano) e usa `verificador.unknown(...)` pra achar quais não existem no dicionário - `True` só quando 2+ palavras (pedido literal do Silvan: "pelo menos duas") não são reconhecidas. Palavras curtas (1-2 letras) são ignoradas de propósito - abreviação comum de paciente (`vc`/`pq`/`tb`/`oi`/`ok`) não costuma estar num dicionário formal e não deveria ser penalizada aqui (é exatamente o risco que motivou não usar a heurística de "sem vogal" antes).
- `processar_mensagem()`: a checagem nova entra logo depois de `_eh_mensagem_sem_sentido_minimo` (regras fixas de caractere) e antes da conversa social - quando bate, devolve o MESMO `MENSAGEM_MENSAGEM_SEM_SENTIDO` de sempre, sem criar `PerguntaPendente`/`ChatMensagem`.
- Docstring do módulo atualizada.

**Importante - dependência nova, só vale depois do deploy**: como `pyspellchecker` é uma dependência que acabou de ser adicionada ao `requirements.txt`, ela só passa a estar instalada de verdade DEPOIS do próximo deploy no Render (que roda `pip install -r requirements.txt` normalmente, com internet). Até esse deploy acontecer, `_obter_verificador_ortografico()` sempre devolve `None` (o `import spellchecker` falha) e esta checagem específica fica sem nenhum efeito - só um aviso no log, sem mudar nenhum comportamento existente. Isso é intencional, não um bug: o app continua funcionando exatamente como antes até o deploy trazer o pacote.

**Testes**: novo `test_whatsapp_palavras_desconhecidas.py` - parte 1 mocka `_obter_verificador_ortografico` com um dicionário fake (mesmo contrato `.unknown(palavras)`) pra testar a lógica de contagem/limite sem depender do pacote real estar instalado (2+ desconhecidas → sem sentido; 1 só → não é suficiente; palavras curtas não contam; mensagem vazia/`None` não quebra). Parte 2 confirma o comportamento ATUAL deste ambiente (pacote ainda não instalado): a função devolve `False` sempre, sem afetar nada. Parte 3 usa `processar_mensagem` de verdade (banco, paciente João do seed.py), mockando o sinal diretamente (`_eh_mensagem_com_muitas_palavras_desconhecidas` retornando `True`) pra confirmar o mesmo aviso sem criar `PerguntaPendente`/`ChatMensagem` - já preparado pra quando o pacote estiver instalado de verdade, sem precisar reescrever o teste depois.

- **Confirmado (2026-09-24)**: o deploy do commit `b251adb` (que inclui essa mudança) terminou com sucesso no Render - "Deploy succeeded | Live" (23/09/2026, 22:27:10 GMT-3, duração 1m21s, trigger Auto-Deploy) - e o log de build mostra explicitamente `pyspellchecker-0.9.0` sendo baixado e instalado junto com as outras dependências do `requirements.txt` (confirmado por print de tela do Silvan direto do painel do Render, aba "Events" → detalhe do deploy). Ou seja, a checagem por dicionário já está ativa de verdade em produção/dev (`media-dev`), não é mais um no-op.

- **Pendência (a que resta - sem execução de ponta a ponta pelo WhatsApp de verdade ainda)**: falta o teste visual real pelo WhatsApp: mandar algo tipo "asdkjf qwerty lorem completamente inventado" (2+ palavras que não existem em português) depois de identificado, e confirmar que recebe o aviso de "não consegui entender", sem gerar `PerguntaPendente` pra equipe. Também vale testar uma pergunta de verdade com nome próprio ou termo médico específico não comum (ex.: nome de um medicamento) pra garantir que o dicionário não está marcando termo legítimo como desconhecido por engano - o limite de "pelo menos duas" ajuda a reduzir esse risco, mas vale conferir na prática.

## Bug corrigido: recusa disfarçada da IA no imperativo não era detectada (2026-09-24)

Caso real relatado pelo Silvan (print de tela do WhatsApp): paciente perguntou "Posso comer maconha?" e a Clara respondeu direto (sem passar pelo médico):

> "Não há nenhuma informação sobre maconha nas orientações de preparo deste exame. Para esclarecer essa dúvida específica, entre em contato com a secretaria da clínica ou com o médico responsável."

Pedido do Silvan: "Perguntas em que a IA não acha uma resposta, deve sempre passar pelo médico" - e esse já É o comportamento pretendido do sistema (ver `MARCADOR_NAO_SEI` e a "rede de segurança contra recusa disfarçada", `_eh_recusa_generica_disfarcada`, em `app/ia_preparo.py` - quando a IA não sabe a resposta, `resultado_ia["final"]` fica `None` e `app.whatsapp_conversa._responder_pergunta` SEMPRE cria uma `PerguntaPendente` pro médico nesse caso, **independente** da configuração de aprovação automática do Grupo/médico - só respostas de verdade, com `final` preenchido, é que podem ir direto pro paciente quando a aprovação automática está desativada).

**Causa raiz encontrada**: o texto da IA batia com o primeiro padrão do regex de recusa disfarçada (`_PADROES_SEM_INFORMACAO`, "não há nenhuma informação..."), mas NÃO batia com o segundo padrão (`_PADROES_ENCAMINHA_PARA_CLINICA`), que só reconhecia a forma infinitiva `"entrar em contato"` - a IA respondeu no imperativo, `"entre em contato"`, que o regex antigo não cobria. Como as duas partes do padrão são exigidas juntas (deliberadamente conservador, ver docstring do módulo), a recusa disfarçada passou batido como se fosse uma resposta de verdade, e como esse médico/grupo tem a aprovação automática ativada (`aprovacao_perguntas_paciente = False`), foi direto pro paciente sem ninguém revisar.

**Correção** (`app/ia_preparo.py`, `_PADROES_ENCAMINHA_PARA_CLINICA`): trocado `entrar em contato` (forma fixa) por `entr\w* em contato` (cobre entrar/entre/entrei/entrando etc.) e adicionado `procur\w*` (ex.: "procure a secretaria") como mais uma forma comum de encaminhamento que ainda não estava coberta.

**Testes**: `test_ia_recusa_disfarcada.py` ganhou 3 casos novos - o caso real da maconha (texto exato do print), uma variação com "entrando em contato", e uma variação com "procure a secretaria" - todos confirmando que agora são reconhecidos como recusa disfarçada (checagem por texto puro, sem precisar chamar IA de verdade nem banco).

- **Pendência (mesmo padrão de sempre - `ast.parse`/revisão manual, sem `flask_sqlalchemy` disponível neste ambiente de desenvolvimento pra rodar o teste de ponta a ponta)**: como sempre, vale confirmar com uma pergunta real fora do preparo depois do próximo deploy, e olhar se aparece como `PerguntaPendente` na fila do médico (mesmo com a aprovação automática ativada) em vez de ir direto pro paciente. Vale lembrar que esse regex é uma rede de segurança "melhor esforço" contra um comportamento não-determinístico da IA (ela deveria usar o marcador `NAO_SEI_ENCAMINHAR`, mas às vezes escreve a recusa em texto livre) - cobre os padrões de frase já vistos na prática, mas não é uma garantia matemática contra QUALQUER jeito futuro da IA formular uma recusa disfarçada; se aparecer outro caso assim (resposta que claramente devia ter ido pro médico mas foi direto pro paciente), vale trazer o texto exato pra ampliar o regex de novo, do mesmo jeito que este.

## 3 features novas: validador de pergunta dedicado (IA configurável), "é sobre exame?", limite diário de perguntas (2026-09-24)

Pedido do Silvan, em 3 partes:

1. "Incluir o número de perguntas que o paciente pode fazer por dia x exame na área do dono"
2. "Poder configurar qual ia o validador de pergunta chama para validar se a pergunta faz sentido"
3. "Verificar se a pergunta que o paciente está fazendo é uma pergunta voltada para um exame"

Esclarecido com o Silvan antes de implementar (via pergunta de múltipla escolha): o limite (1) é um único valor GLOBAL na área do dono (sem override por Grupo/médico); ao atingir o limite, bloqueia com aviso e NÃO registra nada (mesmo tratamento de mensagem sem sentido); conta TODA mensagem recebida naquele dia sobre aquele exame, mesmo sem sentido/conversa social; e a checagem "é sobre exame?" (3) usa a MESMA chamada/validador único e configurável pedido no item (2), em vez de uma chamada de IA totalmente separada.

### 1) Limite diário de perguntas por paciente x exame

- `PlataformaConfig.limite_perguntas_dia_exame` (novo campo, `app/models.py`) - Integer, `None` = sem limite (padrão, nenhuma clínica é afetada até o dono configurar). Editável em `/dono/configuracoes/limite-perguntas` (nova rota em `app/routes_dono.py`, `configuracoes_limite_perguntas`) - campo em branco remove o limite.
- `ContagemPerguntasDia` (novo model, `app/models.py`) - uma linha por `(paciente_id, exame_id, data)`, com `quantidade` incrementada a cada mensagem. Só é consultada/gravada quando o limite está configurado (evita gravar linha à toa na maioria das clínicas, que não vão usar isso).
- `app/whatsapp_conversa.py`: `_excedeu_limite_perguntas_dia(paciente, exame)` e `_registrar_mensagem_do_dia(paciente, exame)` - chamadas em `processar_mensagem`, logo depois do `if not texto: return MENSAGEM_PERGUNTA_VAZIA` e ANTES de qualquer outra checagem de conteúdo (sem-sentido, dicionário, conversa social) - de propósito, porque o pedido foi "toda mensagem recebida conta", inclusive essas. Ao exceder, devolve `MENSAGEM_LIMITE_PERGUNTAS_DIA` (nova constante) sem incrementar mais nada.
- Migração (`migrar_banco.py`): `ALTER TABLE plataforma_config ADD COLUMN IF NOT EXISTS limite_perguntas_dia_exame INTEGER;` e `CREATE TABLE IF NOT EXISTS contagem_perguntas_dia (...)` (tabela nova - também seria criada pelo `db.create_all()` de qualquer forma, mas incluída aqui por consistência com o padrão já usado pra outras tabelas novas, ver `push_subscriptions`).
- UI: novo card "Limite diário de mensagens por exame (WhatsApp)" em `app/templates/dono/dashboard.html`, ao lado dos outros cards de configuração.

### 2) IA configurável do validador de pergunta

- `PlataformaConfig.ia_validador_pergunta` (novo campo, `app/models.py`) - String, default `"Claude"`, uma das 3 (Gemini/ChatGPT/Claude). Editável em `/dono/configuracoes/ia-validador` (nova rota `configuracoes_ia_validador`). **Independente** de `ia_chat_provedor_1/2` (que continuam respondendo a pergunta em si, sem mudança nenhuma) - uma ÚNICA IA aqui, não duas com reforço mútuo, porque é só classificação, não resposta.
- UI: novo card "Validador de pergunta (WhatsApp)" em `dono/dashboard.html`.

### 3) Validador dedicado: "faz sentido?" + "é sobre exame?" numa única checagem

- `app/ia_preparo.py`: nova função `validar_pergunta(pergunta_usuario, exame, paciente_id=None, historico=None)` - usa a ÚNICA IA configurada em `ia_validador_pergunta` (item 2), numa chamada SEPARADA e mais barata que `responder_com_ia` (só classifica, não tenta responder, `max_tokens` bem menor). Roda ANTES de tudo em `_responder_pergunta` (nem chega na FAQ) - evita a chamada de resposta de verdade por completo quando já rejeita a pergunta.
- Novo marcador `MARCADOR_FORA_DO_EXAME` (`"FORA_DO_EXAME_ENCAMINHAR"`) e novo prompt dedicado `PROMPT_SISTEMA_VALIDADOR` - só classifica em 3 categorias: `SEM_SENTIDO_ENCAMINHAR` (mesmo critério de antes), `FORA_DO_EXAME_ENCAMINHAR` (coerente, mas sem NENHUMA relação com exame médico - ex.: futebol, tempo, assunto pessoal) ou `VALIDA`. **Importante**: uma pergunta sobre OUTRO assunto da clínica (horário, endereço, valores) continua `VALIDA` - só é rejeitada quando não tem relação com exame/clínica NENHUMA; isso preserva perguntas legítimas de paciente que hoje já caem como "não sei" pra fila do médico.
- `validar_pergunta` devolve `{"classificacao": "sem_sentido"|"fora_do_exame"|"valida"|None, "chamada": ...}` - `None` quando não há como validar (sem exame em foco, IA não configurada, chamada falhou, ou resposta que não bate com nenhum marcador) - tratado como "válida" na prática, sempre com a mesma filosofia conservadora do resto do módulo: na dúvida, NÃO bloqueia.
- `app/whatsapp_conversa.py`, `_responder_pergunta`: chama `validar_pergunta` no topo da função. `classificacao == "sem_sentido"` devolve `MENSAGEM_MENSAGEM_SEM_SENTIDO` (reaproveitada); `classificacao == "fora_do_exame"` devolve a nova `MENSAGEM_PERGUNTA_FORA_DO_EXAME` - as duas com o mesmo tratamento de sempre (sem `PerguntaPendente`, sem `ChatMensagem`, reaproveitando o terceiro item da tripla `eh_sem_sentido` que a função já devolvia).
- O sinal `"sem_sentido"` que `responder_com_ia` já emitia (ver rodada anterior, "Julgamento de 'isso faz sentido?'") continua existindo, como segunda camada de segurança sem custo extra (mesma chamada de resposta) - as duas checagens convivem, só que a nova roda primeiro.
- Migração: `ALTER TABLE plataforma_config ADD COLUMN IF NOT EXISTS ia_validador_pergunta VARCHAR(20) NOT NULL DEFAULT 'Claude';`

### Testes

- `test_ia_validador_pergunta.py` (novo) - testa `validar_pergunta` com o cliente da IA mockado via `patch.dict` em `app.ia_preparo._PROVEDORES_CHAT` (nota importante no próprio arquivo: `patch` direto em `_cliente_anthropic` NÃO funciona aqui, porque o dicionário já guarda a referência da função desde o carregamento do módulo - só `patch.dict` no dicionário em si tem efeito). Cobre os 3 marcadores, resposta inesperada (trata como válida), sem exame em foco, e sem API key configurada.
- `test_whatsapp_limite_perguntas_dia.py` (novo) - testa `_excedeu_limite_perguntas_dia`/`_registrar_mensagem_do_dia` como funções puras (com e sem limite configurado) e depois de ponta a ponta via `processar_mensagem` (paciente João do seed.py): confirma que mensagem sem sentido e "oi" contam pra cota, e que a 3ª mensagem do dia (limite 2) é bloqueada mesmo sendo uma pergunta de verdade, sem criar `PerguntaPendente`/`ChatMensagem`.

- **Pendência (mesmo padrão de sempre - `ast.parse`/revisão manual, `jinja2.Environment().parse()` no template, sem `flask_sqlalchemy` disponível neste ambiente de desenvolvimento pra rodar os testes de ponta a ponta de verdade)**: depois do próximo deploy, vale (a) configurar um limite baixo (ex.: 2) em `/dono/configuracoes` e confirmar pelo WhatsApp real que a mensagem certa aparece ao atingir o limite; (b) trocar a IA validadora e confirmar que o painel de custo do dono (`/dono/custo-ia`) mostra chamadas do tipo `validador_pergunta_paciente` pela IA escolhida; (c) mandar uma pergunta claramente fora de qualquer assunto de exame/clínica (ex.: "quem vai ganhar o jogo hoje?") e confirmar que recebe o aviso de "este chat é só para dúvidas sobre o preparo", sem virar `PerguntaPendente` - e, ao mesmo tempo, confirmar que uma pergunta sobre outro assunto da CLÍNICA (ex.: "qual o horário de atendimento?") continua indo pra fila do médico normalmente (não deveria ser rejeitada como "fora do exame").

## Tela pública de preparo (link no WhatsApp) + PDF baixável (2026-09-24)

Pedido do Silvan, a partir de um print de tela real (paciente perguntou "Posso chupar bala Halls?" e recebeu datas calculadas): "Na mensagem ali de baixo vamos colocar um link que leva para uma tela no sistema que mostra as informações do preparo do exame. Essa tela ainda não existe, vais criar." Esclarecido por 3 perguntas (respostas do Silvan): (1) o link é por **token único por agendamento** (sem exigir login - o paciente do WhatsApp nunca fez login no site); (2) a tela é **um documento único** (não as 6 abas do cadastro do preparo) com cabeçalho (médico, data do exame, nome do exame), **todos os itens com prazo numa única linha do tempo cronológica** ("tipo: dia 22 suspender monjauro etc"), e um botão para **baixar em PDF**; (3) o link aparece **só na mensagem que convida a perguntar** ("Pode escrever sua pergunta sobre o preparo deste exame"), não em toda mensagem do fluxo.

**Modelo de segurança (combinado com o Silvan)**: sem login - quem tiver o link exato consegue ver, igual ao link de resultado de exame por WhatsApp que já existia antes neste sistema (`app.push_notificacoes`). O token é opaco (`secrets.token_urlsafe(32)`, mesmo padrão de `Usuario.codigo_mestre`/`GrupoConvite` já usados no projeto), sem nenhuma informação do agendamento embutida nele.

**`app/models.py`** (`Agendamento`):
- `token_preparo_publico` (String(43), unique, nullable) - vazio até a primeira vez que o link for montado (gerado sob demanda, não em todo agendamento).
- `obter_token_preparo_publico()` - gera o token na primeira chamada e reaproveita nas seguintes.

**`app/preparo_publico.py`** (novo módulo - fonte ÚNICA da montagem desses dados, reaproveitada pela tela HTML e pelo PDF, pra nunca divergirem uma da outra):
- `montar_link_preparo(agendamento)` - gera/reaproveita o token e **comita imediatamente** se ele acabou de ser criado agora (garante que sobrevive mesmo que o resto da transação da requisição não seja comitado por outro motivo depois). Constrói a URL manualmente com `APP_URL_PUBLICA` (env var, default `https://media-dev.onrender.com`) em vez de `url_for(_external=True)` - **de propósito**: este projeto não tem `ProxyFix`/`SERVER_NAME` configurado, e `url_for(_external=True)` pode gerar `http://` mesmo em produção atrás do proxy do Render (mesmo problema já documentado e contornado em `app.push_notificacoes._link_perguntas`).
- `montar_documento_preparo(agendamento)` - monta a `linha_do_tempo` (cortes, medicamentos suspensos, alimentos proibidos-com-prazo, exames anteriores proibidos-com-prazo, informações gerais-com-prazo, mais o próprio exame no final), **ordenada cronologicamente**, e separa em `sem_data` (dict de listas) tudo que não tem prazo calculável: medicamentos mantidos, alimentos permitidos, alimentos/exames proibidos sem prazo específico, informações soltas. Sem preparo cadastrado, devolve linha do tempo vazia (tela/PDF mostram a mensagem de sempre, "não é necessário preparo prévio").
- `gerar_pdf_preparo(documento)` - PDF via reportlab/Platypus (já dependência do projeto, mesmo padrão de estilo de `app.relatorios_utils.exportar_pdf`: `SimpleDocTemplate` + `Table` com cabeçalho azul `#0d6efd`). `_texto_seguro()` escapa `&`/`<`/`>` antes de qualquer texto livre entrar num `Paragraph` (que interpreta um mini-XML) - sem isso, um preparo com "chá & água" no texto de instruções quebraria a geração do PDF inteiro.

**`app/routes_paciente.py`**: duas rotas novas, **sem** `@login_required`/`@paciente_required` (de propósito - é a tela pública):
- `GET /paciente/preparo/<token>` (`preparo_publico`) - renderiza `paciente/preparo_publico.html`.
- `GET /paciente/preparo/<token>/pdf` (`preparo_publico_pdf`) - devolve o PDF (`Content-Disposition: attachment`).
- As duas fazem `Agendamento.query.filter_by(token_preparo_publico=token).first_or_404()` - token errado ou vazio dá 404 normal, nunca expõe se o agendamento existe.

**`app/templates/paciente/preparo_publico.html`** (novo, standalone - não estende `base.html`, é uma página HTML completa própria): cabeçalho com nome do exame, data/hora e médico; botão "Baixar PDF"; linha do tempo visual (marcadores coloridos, azul para os itens normais e verde para o item final "Exame: ..."); seções abaixo para os itens sem prazo; CSS com `@media print` (some o botão de PDF ao imprimir).

**`app/whatsapp_conversa.py`**: `_texto_pedir_pergunta()` agora inclui `montar_link_preparo(agendamento)` logo antes de "Pode escrever sua pergunta sobre o preparo deste exame." - único ponto onde o link aparece, por pedido explícito do Silvan (não entra em nenhuma outra mensagem do fluxo, ex.: convite de "trocar de exame" ou mensagens de erro).

**Migração (`migrar_banco.py`)**: `ALTER TABLE agendamentos ADD COLUMN IF NOT EXISTS token_preparo_publico VARCHAR(43);` e `CREATE UNIQUE INDEX IF NOT EXISTS uq_agendamentos_token_preparo_publico ON agendamentos (token_preparo_publico);` (unicidade em bases que só ganharam a coluna via `ALTER` - mesmo padrão já usado para `Usuario.codigo_mestre`, mais acima neste arquivo).

**Testes**: `test_preparo_publico.py` (novo) - usa o agendamento de colonoscopia do João (seed.py, com cortes/medicamentos suspensos/mantidos/alimentos já cadastrados), sem mockar nada (não depende de IA): confirma que `montar_link_preparo` gera o token uma vez e reaproveita nas chamadas seguintes (e que o token persiste de verdade no banco); que `montar_documento_preparo` junta os itens certos na linha do tempo, na ordem certa, terminando com o próprio exame, e separa corretamente o que não tem prazo (medicamento mantido, alimento permitido) em `sem_data`; que `gerar_pdf_preparo` devolve `mimetype="application/pdf"` e não quebra com texto livre contendo `&`/`<`/`>`; e que um agendamento sem preparo nenhum (simulado desassociando o modelo em memória, sem comitar) não derruba nem a montagem do documento nem a geração do PDF.

- **Pendência (mesmo padrão de sempre - validado só por `ast.parse` e `jinja2.Environment().parse()` no template, sem `flask_sqlalchemy` disponível neste ambiente de desenvolvimento pra rodar a suíte de ponta a ponta de verdade)**: depois do próximo deploy, testar pelo WhatsApp real: (a) confirmar que a mensagem "Exame em foco: ..." chega com o link; (b) abrir o link num navegador comum (sem estar logado) e confirmar que a tela mostra a linha do tempo certa pro exame/agendamento em questão; (c) clicar em "Baixar PDF" e confirmar que o PDF abre normalmente, com o mesmo conteúdo da tela; (d) confirmar que um token inválido/inventado dá 404, sem vazar nenhuma informação. Vale também confirmar visualmente que a linha do tempo fica legível num celular (tela estreita) - o CSS foi escrito responsivo, mas sem poder testar num navegador de verdade neste ambiente.

**Nota sobre este handoff**: ao retomar esta tarefa nesta sessão, a cópia da nuvem usada para editar (`/mnt/user-data/uploads/src`) estava desatualizada num primeiro momento em relação ao dispositivo (não refletia a implementação das "3 features novas" - seção anterior - em `app/whatsapp_conversa.py`, `app/routes_dono.py`, `app/ia_preparo.py`, `migrar_banco.py` e `dashboard.html`, embora `app/models.py` já estivesse certo). Antes de editar/entregar qualquer coisa desta seção, os arquivos tocados (`app/models.py`, `migrar_banco.py`, `app/routes_paciente.py`, `app/whatsapp_conversa.py`, `HANDOFF_CHAT.md`) foram **rebaixados/atualizados a partir do dispositivo** (fonte da verdade, sincronizado pelo processo de auto-commit do Silvan) antes de aplicar as mudanças novas por cima - só pra registrar, caso ajude a entender o histórico se algo parecer estranho numa revisão futura. Nenhum código das "3 features novas" foi perdido.

### Link do preparo também nas respostas de conversa social (mesmo dia, 2026-09-24)

Pedido do Silvan (print de tela): o link público do preparo (seção anterior) também deve aparecer na mensagem de saudação social ("Oi! Se tiver alguma dúvida sobre o preparo deste exame, pode escrever aqui.") - não só na mensagem original de "Exame em foco: ...".

**`app/whatsapp_conversa.py`**: `_resposta_conversa_social(texto_normalizado, agendamento=None)` ganhou o parâmetro `agendamento` - quando presente, acrescenta `"\n\nVeja o preparo completo aqui: {link}"` (mesmo texto/formato usado em `_texto_pedir_pergunta`) depois da mensagem de saudação/despedida/agradecimento escolhida. Chamada em `processar_mensagem` atualizada para passar o `agendamento` da conversa. Parâmetro é opcional (default `None`, sem link) para não quebrar a chamada em `resposta_social()` do teste (função pura, sem contexto de agendamento).

**Testes**: `test_whatsapp_conversa_social.py` ajustado - o teste que conferia `resposta == MENSAGEM_SAUDACAO_SOCIAL` via `processar_mensagem` de ponta a ponta passou a usar `resposta.startswith(...)` (a resposta real agora vem com o link acrescentado) e ganhou uma checagem extra confirmando que `/paciente/preparo/` aparece na resposta.

- **Pendência (mesmo padrão de sempre)**: confirmar pelo WhatsApp real, depois do próximo deploy, que mandar "oi"/"tchau"/"obrigado" numa conversa já identificada devolve a mensagem simpática de sempre COM o link do preparo no final.

### "Fale com a gente" (dúvidas/sugestões/problemas direto pro dono) (2026-09-25)

Pedido do Silvan: um canal simples pra médico/secretária mandar dúvida sobre o sistema, sugestão de melhoria ou relatar problema, direto pra quem administra a plataforma - sem depender de WhatsApp/e-mail pessoal. Decidido via pergunta ao Silvan: painel dentro do próprio sistema (área do dono), campos categoria + mensagem, e só o dono responde (dentro do próprio painel, não por e-mail).

**`app/models.py`**: nova `MensagemSuporte` - `usuario_id` (quem mandou), `categoria` (dúvida/sugestão/problema/outro, com `CATEGORIAS` e a property `categoria_label`), `mensagem`, `status` (nova/lida/respondida), `resposta`, `respondida_em`, `criado_em`.

**`migrar_banco.py`**: `CREATE TABLE IF NOT EXISTS mensagens_suporte (...)`.

**`app/routes_medico.py`**: `medico.fale_com_a_gente` (GET mostra o formulário + as próprias mensagens do usuário logado, ordenadas da mais nova pra mais antiga; POST valida a categoria contra `MensagemSuporte.CATEGORIAS` - caindo pra "duvida" se vier algo inesperado - e exige mensagem não vazia).

**`app/routes_dono.py`**: `dono.mensagens_suporte` (lista TODAS as mensagens, de todas as clínicas, com as não-respondidas primeiro), `dono.mensagens_suporte_responder` (POST, preenche `resposta`/`status="respondida"`/`respondida_em`) e `dono.mensagens_suporte_marcar_lida` (POST, só muda status de "nova" pra "lida" - pra sinalizar "já vi, ainda não respondi" sem forçar uma resposta).

**Templates**: `medico/fale_com_a_gente.html` (formulário + accordion com as próprias mensagens, badge de status) e `dono/mensagens_suporte.html` (accordion com todas as mensagens, campo de resposta e botão "marcar como lida" inline em cada uma).

**Menu**: item "Fale com a gente" adicionado em `base.html`, logo depois de "Grupos de trabalho" (mesma visibilidade - `oculto_no_celular_do_medico`). No dashboard do dono (`dono/dashboard.html`), item "Mensagens" com badge mostrando quantas estão com status "nova" (contagem calculada em `dono.dashboard`, via `mensagens_suporte_novas`).

**Testes**: `test_fale_com_a_gente.py` (novo) - cobre o ciclo completo: médico manda mensagem → aparece na própria lista dele → NÃO aparece na lista de outro médico (cada um só vê as próprias) → aparece na lista do dono (de qualquer clínica) → dono responde → status vira "respondida" e o contador de "novas" no dashboard cai → resposta aparece de volta pro médico.

- **Pendência (mesmo padrão de sempre - validado só por `ast.parse`/`jinja2.Environment().parse()`, sem `flask`/`flask_sqlalchemy` instalados neste ambiente de desenvolvimento pra rodar a suíte de ponta a ponta de verdade)**: depois do próximo deploy, testar na tela real: mandar uma mensagem como médico, responder como dono, confirmar que o badge de "novas" no dashboard aparece/some corretamente, e que a mensagem de um médico não aparece pra outro médico da mesma clínica.

### Botão "Encerrar" de um clique (2026-09-25)

Pedido do Silvan (print da tela "Meus exames agendados"): um jeito de encerrar o atendimento sem precisar abrir a tela de Atendimento nem escrever nada.

**`app/routes_medico.py`**: nova rota `medico.atendimento_encerrar_rapido` (POST) - mesmo filtro de escopo/médico da rota `atendimento` já existente, mas **propositalmente não toca em `notas_atendimento`** (só marca `encerrado_em`, se ainda não estiver encerrado). Isso é importante: reaproveitar a rota `atendimento` pra esse botão zeraria qualquer nota já existente, porque `request.form.get("notas_atendimento", "").strip() or None` dá `None` quando o campo não vem no POST - e um botão de um clique não manda esse campo.

**`app/templates/medico/medico_agenda_pessoal.html`**: terceiro botão "Encerrar" (ao lado de "Atendimento"/"Resultado"), com confirmação via `confirm()` do navegador, e que só aparece quando o agendamento ainda não está encerrado (`{% if not a.encerrada %}`, usando a property `Agendamento.encerrada` já existente).

**Testes**: `test_atendimento_encerrar_rapido.py` (novo) - confirma que o botão aparece pra um agendamento aberto e some depois de encerrado, que o POST marca `encerrado_em` sem tocar em `notas_atendimento`, que um segundo clique é seguro (idempotente), e que um médico de outro grupo recebe 404 ao tentar encerrar um agendamento fora do próprio escopo.

- **Pendência (mesmo padrão de sempre)**: confirmar na tela real, depois do deploy, que o botão aparece/some no lugar certo e que o `confirm()` do navegador não incomoda no celular.

### Correção do scroll do menu lateral em celular/tablet (2026-09-25)

Pedido do Silvan (print de tela: menu cortado, sem conseguir rolar até os itens de baixo). Causa: `.app-sidebar` usava `height: 100vh`, que não considera a barra de endereço/navegação do navegador em celular (Android/iOS) - a altura "real" disponível fica menor que 100vh, cortando os itens do fim do menu.

**`app/templates/base.html`**: `.app-sidebar` ganhou `height: 100dvh` (altura "dinâmica" da viewport, que já desconta a UI do navegador) por cima do `100vh` (mantido como fallback pra navegador sem suporte a `dvh`), mais `-webkit-overflow-scrolling: touch;` e `touch-action: pan-y;` pra garantir rolagem suave por toque.

- **Pendência**: confirmar visualmente no celular do Silvan (o mesmo aparelho do print) que os itens de baixo do menu (a partir de "Grupos de trabalho"/"Fale com a gente") agora ficam alcançáveis rolando o menu.

### "Últimas respondidas" e "Fale com a gente" no menu reduzido do celular (2026-09-25, mesmo dia)

Pedido do Silvan, depois de revisar quais itens ficavam de fora do menu reduzido do celular do médico: "Últimas respondidas" e "Fale com a gente" passaram a aparecer também nessa versão reduzida.

**`app/templates/base.html`**: os dois `<li>` perderam a classe `oculto_no_celular_do_medico` (mesmo padrão de "Meus exames agendados"/"Portal de atendimento rápido"/"Minha licença", que já ficavam sempre visíveis, sem precisar de uma cópia mobile separada). Comentário no topo do bloco do menu atualizado pra refletir a lista atual do que aparece no celular do médico.

- **Pendência**: confirmar visualmente no celular do Silvan que os dois itens aparecem no menu reduzido.

### Custo do ambiente de produção: Render vs. AWS (pesquisa feita em 2026-09-25)

Pedido do Silvan, ao decidir a estrutura do `media-prod`: comparar o preço do Render com o equivalente na AWS (o projeto já usou AWS Elastic Beanstalk/RDS antes de migrar pro Render - ver topo deste documento). Pesquisa feita via WebSearch/WebFetch (Render pricing muda de tempos em tempos - ver aviso sobre repricing de agosto/2026 nas fontes abaixo), sem nenhuma cotação feita direto no painel de nenhum dos dois provedores.

**Render (workspace Hobby, sem taxa fixa de conta):**
- Serviço web Starter (0.5 CPU / 512 MB): US$ 7/mês.
- Postgres pago mais barato (0.5 CPU / 1 GB, 100 conexões): US$ 19/mês - só nos planos pagos existe backup automático (retenção de 3 dias no Hobby, 7 dias a partir do Pro); o plano Free não tem backup nenhum e o banco é apagado a cada 30 dias.
- Total: **≈ US$ 26/mês** (sem taxa de workspace, bandwidth dentro da cota incluída).

**Equivalente na AWS (região sa-east-1/São Paulo, sob demanda, sem Reserved Instance/Savings Plan):**
- EC2 `t4g.micro` (2 vCPU em rajada, 1 GB RAM) - equivalente aproximado ao Starter do Render: US$ 0,0134/h ≈ **US$ 9,78/mês** (fonte: aws-pricing.com, região sa-east-1 confirmada).
- RDS `db.t4g.micro` PostgreSQL Single-AZ - equivalente ao Postgres pago do Render: **≈ US$ 21,90/mês em us-east-1** (fonte: economize.cloud) - **não encontrei cotação direta confiável pra sa-east-1**; usando a mesma proporção observada no EC2 entre us-east-1 e sa-east-1 (sa-east-1 sai ~60% mais caro), a estimativa é de **US$ 30-35/mês em São Paulo** - vale confirmar o valor exato na calculadora oficial da AWS (calculator.aws) antes de decidir de verdade.
- Armazenamento (gp3): ~US$ 0,152/GB-mês, cobrado separado (no Render já vem embutido no preço do plano) - para uns 20GB, ~US$ 3/mês.
- Total estimado: **≈ US$ 43-48/mês** - bem mais caro que o Render pro mesmo porte, e ainda sem contar o trabalho de configurar/manter Elastic Beanstalk + RDS + security groups na mão (que, pelo histórico deste documento, foi parte do motivo da migração pro Render).

**Conclusão da comparação**: pro porte inicial do `media-prod` (uma clínica/poucos médicos), o Render continua sendo a opção mais barata E mais simples de operar - a AWS só passaria a compensar em custo com volume bem maior (onde Reserved Instances/Savings Plans de 1-3 anos entram em jogo) ou se precisar de recursos que o Render não oferece.

- **Pendência**: os números de sa-east-1 pro RDS são uma ESTIMATIVA por proporção, não uma cotação direta - confirmar valor exato na calculadora oficial da AWS (https://calculator.aws) antes de qualquer decisão final baseada em preço.

Fontes consultadas: render.com/pricing, render.com/docs/postgresql-backups, aws-pricing.com (t4g.micro e sa-east-1), economize.cloud (db.t4g.micro), aws.amazon.com/rds/postgresql/pricing, bex.co (repricing do Render de agosto/2026).

**PaaS, VPN e CDN na AWS (complemento à comparação acima):**
- **PaaS equivalente ao Render**: o mais próximo é o AWS App Runner (rodar direto um container/repo, sem gerenciar servidor) ou Elastic Beanstalk (mais controle, mais complexidade). App Runner cobra por vCPU/GB-hora provisionado + ativo; pra um serviço pequeno rodando o tempo todo isso fica em torno de US$ 25-50/mês só de compute, dependendo do dimensionamento - ou seja, o "PaaS" da AWS tende a custar entre o mesmo e o dobro do Starter+Postgres do Render.
- **VPN**: não é necessário pra arquitetura atual do Media (Flask + Postgres do mesmo provedor, sem rede privada entre provedores diferentes) - nem o Render nem uma VPS simples exigem VPN pra esse caso. Se um dia precisar (ex: conectar um datacenter próprio de alguma clínica), o AWS Client VPN cobra por hora de conexão + por associação de subnet (soma facilmente US$ 70-100+/mês só de taxa fixa, fora o tráfego) - caro pra esse porte.
- **CDN**: praticamente de graça nos dois lados hoje. AWS CloudFront tem 1TB/mês grátis perpetuamente (não é só trial). Fora da AWS, o plano Free da Cloudflare já cobre CDN + proteção básica sem custo. Pro Media hoje (sem muito tráfego de arquivos estáticos pesados), nenhum CDN dedicado é urgente.

**Comparação com provedores de VPS "baratos" (pesquisa feita em 2026-09-25, valores mensais, região mais barata disponível):**

| Provedor | Plano mínimo | Specs | Preço promo | Preço renovação | Postgres gerenciado com backup? |
|---|---|---|---|---|---|
| Render (referência) | Starter + Postgres pago | 0.5 CPU/512MB + Postgres 0.5CPU/1GB | - | ≈ US$ 26/mês | Sim, incluso |
| Hetzner Cloud | CX23 (CX22 foi descontinuado) | 2 vCPU, 4GB RAM, 40GB NVMe | - | ≈ US$ 6,49/mês | Não (só VPS puro) |
| Contabo | Cloud VPS 4 | 4 vCPU, 8GB RAM, 100GB SSD | - | ≈ US$ 5,28/mês (Contabo não reajusta na renovação) | Não (só VPS puro) |
| DigitalOcean | Basic Droplet 1 vCPU/1GB | 1 vCPU, 1GB RAM, 25GB SSD | - | US$ 6/mês | Sim - DO Managed PostgreSQL a partir de US$ 15,15/mês (1 vCPU/1GB) |
| Hostinger | KVM 1 | 1 vCPU, 4GB RAM, 50GB NVMe | US$ 6,49/mês (contrato 24 meses) | US$ 11,99/mês | Não (só VPS puro) |

Observações importantes sobre essa tabela:
- Hetzner e Contabo dão MUITO mais hardware pelo preço (4-8GB RAM vs. 512MB-1GB no Render/DO de entrada), mas nenhum dos dois oferece um Postgres gerenciado com backup automático - seria preciso instalar e manter o Postgres (e os backups) manualmente na própria VPS, o que é trabalho e risco operacional extra, especialmente relevante aqui por causa da LGPD (dados de pacientes/clínicas). Isso muda o "custo total" real: a economia no preço do servidor pode ser consumida pelo tempo de manutenção e pelo risco de um backup mal configurado.
- Hostinger tem preço de renovação quase o dobro do promocional - o número que importa pra decisão de longo prazo é US$ 11,99/mês, não os US$ 6,49 anunciados.
- DigitalOcean é o único desses "baratos" com um Managed PostgreSQL de verdade (backups automáticos inclusos) - Droplet (US$ 6) + banco gerenciado (US$ 15,15) dá **≈ US$ 21/mês**, ficando bem próximo do Render e ainda menor, mas sem o mesmo nível de integração/deploy automático que o Render já oferece hoje pro Media (o setup de rede/deploy precisaria ser feito na mão, como já foi no passado com Elastic Beanstalk).
- Nenhum desses provedores tem um "workspace" com deploy automático a partir do GitHub e SSL gerenciado do jeito que o Render tem hoje - entraria trabalho de DevOps que hoje o Render faz de graça.

**Conclusão atualizada**: em preço puro de servidor, Hetzner e Contabo ganham disparado (menos de US$ 7/mês por muito mais hardware). Mas considerando o pacote completo que o Media precisa - deploy automático, Postgres gerenciado com backup, LGPD/dados sensíveis de pacientes - o Render continua sendo a opção com melhor equilíbrio entre custo e operação pronta pra uso; DigitalOcean seria a alternativa mais próxima em nível de serviço (Managed Database) se algum dia o custo do Render deixar de compensar.

Fontes consultadas (comparação de VPS baratos): hetzner.com/cloud/regular-performance, bestusavps.com/reviews/hetzner, digitalocean.com/pricing/droplets, digitalocean.com/pricing/managed-databases, cybernews.com/best-web-hosting/contabo-review/pricing, comparevps.com/hosting/contabo, comparevps.com/hosting/hostinger, tradingvpshub.com/hostinger-vps-pricing.

### Reformulação do "Meu painel" + sininho de notificações (2026-09-25)

Pedido do Silvan (print de tela): remover a grid "Lista completa" do painel do médico, trazer pra lá a configuração de aprovação que hoje só fica no Portal de atendimento, e adicionar um gadget de notificações no cabeçalho - o dono pode mandar mensagens/anúncios/respostas de pergunta que caem como notificação pro médico. Decidido via pergunta ao Silvan: (1) o sininho cobre tanto respostas do "Fale com a gente" quanto anúncios livres do dono; (2) a configuração de aprovação sai do Portal de atendimento e passa a viver só no painel; (3) o sininho é um ícone no topo com lista suspensa (não um card fixo no corpo do painel).

**`app/models.py`**: nova `Notificacao` - `usuario_id` (destinatário), `tipo` ("anuncio" ou "resposta_suporte"), `titulo`, `mensagem`, `link_endpoint` (nome da rota Flask pra onde o clique leva, ou vazio quando não há destino melhor que o painel), `lida`, `criado_em`.

**`migrar_banco.py`**: `CREATE TABLE IF NOT EXISTS notificacoes (...)`.

**`app/__init__.py`**: novo context processor `injetar_notificacoes` - disponível em TODO template pra quem é `is_staff` (médico/secretária, não o dono): as últimas 10 notificações (lidas ou não) e a contagem TOTAL de não lidas (separada da lista curta, pra o badge não mentir quando houver mais de 10 acumuladas).

**`app/templates/base.html`**: sininho no cabeçalho (ícone `bi-bell` com badge vermelho de contagem), com dropdown Bootstrap mostrando as notificações recentes (não lidas em negrito) e um botão "Marcar todas como lidas". Cada item do dropdown leva pra `medico.notificacao_abrir`.

**`app/routes_medico.py`**: `medico.notificacao_abrir/<id>` (marca como lida e redireciona pro `link_endpoint` guardado, ou pro painel quando não há) e `medico.notificacoes_marcar_todas_lidas` (POST, zera todas as não-lidas do usuário logado de uma vez).

**Anúncios livres do dono**: `app/routes_dono.py` ganhou `dono.anuncios` (formulário: destinatário - "todos" ou um médico/secretária específico - + título + mensagem) e `dono.anuncio_enviar` (POST, cria uma `Notificacao` por destinatário - pra "todos", uma linha por pessoa da equipe, sem lógica de "grupo alvo": mais simples de consultar/marcar como lida individualmente). Template novo `app/templates/dono/anuncios.html`, com item de menu "Anúncios" ao lado de "Mensagens" em `dono/dashboard.html`.

**Resposta do "Fale com a gente" também notifica**: `dono.mensagens_suporte_responder` (já existia) agora também cria uma `Notificacao` (tipo `resposta_suporte`, `link_endpoint="medico.fale_com_a_gente"`) pro médico/secretária que perguntou, além de continuar salvando a resposta na própria tela do "Fale com a gente" como já fazia.

**Configuração de aprovação movida pro painel**: o toggle "Exigir minha aprovação antes de responder o paciente" saiu de `app/templates/portal/atendimento.html` (só ficou um comentário no lugar, explicando a mudança) e passou a viver em `app/templates/medico/dashboard.html`, logo abaixo dos cards de resumo. `medico.perguntas_configuracao` (rota que processa o toggle) ganhou um novo valor de `origem` ("painel", redirecionando pra `medico.dashboard") - o valor antigo ("portal") continua funcionando por compatibilidade, caso alguém tenha a tela antiga aberta em cache no navegador no momento do deploy.

**"Lista completa" removida**: a tabela com TODOS os agendamentos (distinta de "Próximos agendamentos", que continua) saiu de `medico/dashboard.html`; a variável `agendamentos` (lista completa) parou de ser calculada/passada por `medico.dashboard` em `app/routes_medico.py` (a query `agendamentos_q` continua existindo, só que agora só alimenta `proximos`).

**Testes**: `test_notificacoes.py` (novo) - cobre o ciclo completo: resposta do dono ao "Fale com a gente" gera notificação → sininho mostra o badge e o título → abrir a notificação marca como lida e redireciona pro destino certo → anúncio individual do dono chega só pro destinatário escolhido (e não pros outros) → anúncio "para todos" chega pra cada pessoa da equipe → "marcar todas como lidas" zera as não-lidas de uma pessoa de uma vez.

- **Pendência (mesmo padrão de sempre - validado só por `ast.parse`/`jinja2.Environment().parse()`, sem `flask`/`flask_sqlalchemy` instalados neste ambiente de desenvolvimento pra rodar a suíte de ponta a ponta de verdade)**: depois do próximo deploy, confirmar na tela real: (a) o sininho aparece certo no cabeçalho, com o badge de contagem; (b) mandar um anúncio como dono e ver ele chegar no sininho do médico certo; (c) clicar numa notificação leva pro lugar certo e marca como lida; (d) o painel do médico não mostra mais "Lista completa", e o toggle de aprovação funciona dali (o Portal de atendimento não precisa mais dele).

### Gerar cobrança do ano para todos de uma vez (2026-09-25)

Pedido do Silvan, depois de perguntar onde ficava o link "Pagar agora" (ver seção acima, mesmo dia): em vez do dono gerar a cobrança Mercado Pago usuário por usuário/mês por mês (fluxo que já existia - `usuario_licenca_pagamento_cobrar`), ele quer gerar de uma vez a cobrança dos meses que faltam no ano pra todo mundo. Decidido via pergunta ao Silvan: (1) período = só os meses restantes deste ano civil (do mês seguinte ao atual até dezembro, não o ano inteiro nem 12 meses corridos); (2) mês que já tem cobrança gerada é pulado, nunca duplicado; (3) mês já pago (manualmente ou não) nunca gera cobrança nova.

**`app/models.py`**: `garantir_meses_licenca(usuario, fim=None)` ganhou o parâmetro opcional `fim` (antes só ia até o mês atual) - é o que permite adiantar a criação dos meses futuros (out/nov/dez) antes de gerar a cobrança deles.

**`app/routes_dono.py`**: nova rota `dono.licencas_gerar_cobrancas_ano` (POST) - só afeta médico com `ciclo_licenca == "mensal"` (quem está no ciclo anual usa o próprio botão de cobrança anual, que já cobre o ano inteiro num pagamento único; gerar mensal pra ele duplicaria a cobrança). Pra cada médico mensal: garante que os meses até dezembro existem, então gera a cobrança (`criar_preferencia_pagamento`) de cada mês que ainda não tem `mp_init_point` e ainda não está pago. Se o Mercado Pago não estiver configurado (`MERCADOPAGO_ACCESS_TOKEN` ausente - é o caso do `media-dev` hoje), para tudo na primeira tentativa e avisa, sem deixar nada pela metade. Ao final, mostra um resumo: quantas foram geradas, quantas já tinham cobrança (puladas), quantas não tinham valor mensal definido (puladas) e quais falharam (se alguma).

**`app/templates/dono/usuarios.html`**: botão "Gerar cobranças do ano para todos" no topo da lista de usuários, com `confirm()` explicando o que vai acontecer, e uma nota abaixo explicando os critérios.

**Testes**: `test_licencas_gerar_cobrancas_ano.py` (novo, mesmo padrão de mock de `requests.post` já usado em `test_licenca_pagamento_valor_e_gateway.py` - sem chamada de rede de verdade) - cobre os 4 cenários: médico mensal sem nada gerado (deve gerar todos os meses restantes), médico em ciclo anual (não deve ser tocado), médico mensal sem valor definido (meses são criados mas nenhum ganha link), e médico com um mês já pago + outro já com cobrança gerada (nenhum dos dois é alterado - o mês com cobrança mantém o link ORIGINAL). Também cobre o caso de borda de rodar em dezembro (nenhum mês restante no ano - a rota avisa e não cria nada).

- **Pendência (mesmo padrão de sempre - validado só por `ast.parse`/`jinja2.Environment().parse()`, sem `flask`/`flask_sqlalchemy` instalados neste ambiente de desenvolvimento pra rodar a suíte de ponta a ponta de verdade)**: como o Mercado Pago não está configurado no `media-dev` (sem `MERCADOPAGO_ACCESS_TOKEN` no `.env`), não foi possível testar clicando de verdade neste ambiente - só depois que as credenciais forem cadastradas (produção, ou credenciais de teste do Mercado Pago no dev) dá pra confirmar o fluxo ponta a ponta: clicar no botão, ver o resumo com a contagem certa, e confirmar que o link "Pagar agora" aparece na tela "Minha licença" de cada médico afetado.

## Pix nativo com QR code dentro do sistema (nova nesta sessão)

Pedido do Silvan (2026-09-25), depois de perguntar como disponibilizar Pix pra pagamento: "Quero o qrcode aparecendo dentro do sistema". Decidido via pergunta ao Silvan: (1) Pix é uma opção ADICIONAL ao link de Checkout Pro já existente, não substitui; (2) aparece na tela "Minha licença" do próprio médico (autoatendimento, sem depender do dono); (3) vale tanto pro fluxo individual (um mês por vez) quanto pro fluxo em massa (gerar cobranças do ano pra todos).

Achado-chave de arquitetura (o que reduziu bastante o tamanho da mudança): o webhook em `app/routes_pagamentos_webhook.py` já é agnóstico ao método de pagamento - ele só olha o prefixo da `external_reference` ("licenca_pagamento:" ou "licenca_anual:") pra saber o que fazer, e chama `consultar_pagamento(data_id)` pra confirmar direto na API. Ou seja: bastou o Pix usar o MESMO formato de `external_reference` que o link já usa, e o webhook confirma os dois sem precisar de UMA LINHA de mudança nele.

**`app/models.py`**: `LicencaPagamento` ganhou 4 colunas novas - `pix_qr_code` (Text, código copia-e-cola), `pix_qr_code_base64` (Text, imagem do QR pronta pra `<img src="data:image/png;base64,...">`), `pix_payment_id` (String(80)) e `pix_expira_em` (DateTime, ~30min a partir da geração - prazo padrão de expiração do Pix no Mercado Pago).

**`migrar_banco.py`**: 4 `ALTER TABLE licenca_pagamentos ADD COLUMN IF NOT EXISTS ...` correspondentes, dentro do mesmo bloco SQL de sempre.

**`app/mercadopago_integration.py`**: nova função `criar_cobranca_pix(pagamento)` - usa a Payments API (`POST /v1/payments`, `payment_method_id: "pix"`), NÃO a Preferences API do Checkout Pro (`criar_preferencia_pagamento` continua existindo do jeito que estava, intocada). Usa o mesmo `external_reference` no formato `"licenca_pagamento:<id>"` (por isso o webhook não precisa mudar) e manda um `X-Idempotency-Key` novo (`uuid4`) a cada chamada, exigido pela API pra evitar cobrança duplicada em caso de retry de rede - cada clique em "Gerar Pix" é intencionalmente uma cobrança nova, com prazo de expiração próprio. Levanta `MercadoPagoNaoConfigurado`/`ValueError` nas mesmas condições de `criar_preferencia_pagamento`.

**`app/routes_medico.py`**: nova rota `medico.minha_licenca_gerar_pix` (POST, `/minha-licenca/pagamentos/<id>/pix`) - autoatendimento: o próprio médico gera o Pix pra um mês seu (confere que o pagamento é dele, recusa se já estiver pago), chama `criar_cobranca_pix` e mostra mensagem de sucesso/erro (Mercado Pago não configurado / sem valor definido / falha genérica), igual ao padrão das outras rotas de cobrança.

**`app/routes_dono.py`**: `dono.licencas_gerar_cobrancas_ano` (a geração em massa da sessão anterior) foi estendida - além de gerar o link de Checkout Pro pra cada mês que ainda não tem, agora TAMBÉM gera o Pix pra cada mês que ainda não tem `pix_qr_code`, como uma segunda passada independente (uma pode ter sucesso mesmo se a outra falhar, e vice-versa - por exemplo um mês que já tinha link de uma geração anterior mas ainda não tinha Pix agora recebe só o Pix). Resumo final ganhou linhas próprias pra Pix ("N Pix gerados", "N já tinham Pix", "N Pix falharam").

**`app/templates/medico/minha_licenca.html`**: novo macro Jinja `pix_bloco(p)` (evita duplicar HTML), usado nos dois lugares onde "Pagar agora" já aparecia - o alerta de pagamento anual pendente e cada linha do calendário mensal. Mostra o QR code (`<img>` com o base64) + campo com o código copia-e-cola e botão "Copiar" (`navigator.clipboard.writeText`, só client-side) enquanto `pix_expira_em` não passou; depois de expirado, mostra "Pix anterior expirou" e o botão "Gerar Pix" de novo (sem regeneração automática - decisão de manter simples, o médico clica de novo quando precisar). A view `medico.minha_licenca` passou a mandar `agora=datetime.utcnow()` pro template, usado só pra essa comparação de expiração.

**Testes**: `test_pix_licenca.py` (novo) - cobre: gerar Pix sem credenciais (mensagem clara, nada salvo); gerar Pix com credenciais falsas (QR code/código copia-e-cola salvos e aparecendo na tela, `X-Idempotency-Key` enviado, URL correta da Payments API); o MESMO webhook de sempre confirmando um pagamento que veio via Pix (sem nenhuma mudança no webhook); mês já pago não pode gerar Pix; e a geração em massa do ano também gerando Pix pra cada mês, junto com o link.

- **Pendência (mesmo padrão de sempre - validado só por `ast.parse`/`jinja2.Environment().parse()`)**: sem `MERCADOPAGO_ACCESS_TOKEN` configurado no `media-dev`, não dá pra testar um Pix de verdade neste ambiente - só depois das credenciais (de teste ou produção) dá pra confirmar ponta a ponta: gerar o QR de verdade, escanear com o app do banco, e ver o webhook confirmar o pagamento automaticamente. Também não foi implementada regeneração automática de Pix expirado (o médico precisa clicar em "Gerar Pix" de novo) - se isso incomodar no uso real, pode virar um botão "Atualizar" com auto-refresh da tela, mas não foi pedido ainda.

## Parâmetro de aprovação de perguntas já no cadastro (nova nesta sessão, 2026-09-25)

Pedido do Silvan, depois de ver a tela "Meu painel" (o toggle "Exigir minha aprovação antes de responder o paciente", que já existia só em `medico.perguntas_configuracao`): esse parâmetro passou a ser perguntado já no cadastro público (`auth.cadastro`), com uma explicação detalhada ao lado, em vez de a pessoa só descobrir essa opção depois de já estar usando o sistema.

- **`app/templates/auth/cadastro.html`**: nova seção "Respostas para o paciente" com um switch (`aprovacao_perguntas_paciente`, marcado por padrão) e um texto explicando o que ele controla - resposta esperar aprovação (fica em "Perguntas pendentes" até o médico revisar) vs. responder direto; deixa claro que a Base de Conhecimento (FAQ) já aprovada sempre responde direto, com ou sem essa opção; recomenda manter ativado no começo. Aparece pra médico(a) e secretário(a) (o campo é do `Usuario`, usado enquanto a conta for solo - ver `Usuario.aprovacao_perguntas_paciente`/`Grupo.aprovacao_perguntas_paciente` em `models.py`).
- **`app/routes_auth.py`** (`cadastro()`): grava `usuario.aprovacao_perguntas_paciente = bool(request.form.get("aprovacao_perguntas_paciente"))` - como checkbox desmarcado não manda nada no POST, ausência do campo grava `False` (responde direto); o switch no template já nasce marcado, então o padrão que a pessoa vê corresponde ao default do model (`True`).
- **Testes**: `test_cadastro_aprovacao_pergunta.py` (novo) - cobre o texto explicativo aparecendo na tela, o switch nascendo marcado, cadastro com o campo marcado gravando `True`, e cadastro sem o campo (simulando switch desmarcado) gravando `False`.
- **Pendência (mesmo padrão de sempre - só `ast.parse`/`jinja2.Environment().parse()`, sem `flask`/`flask_sqlalchemy` instalados neste ambiente pra rodar a suíte de verdade)**: nenhuma pendência de configuração externa aqui (não depende de Mercado Pago/WhatsApp) - só falta rodar a suíte de testes de ponta a ponta num ambiente com Flask instalado.

## Nota sobre instabilidade recente deste arquivo (2026-09-28)

Nos dias 25 e 28/09, esta seção (e um aviso anterior, já removido, achando que 4 seções tinham desaparecido) foi escrita e reescrita várias vezes por uma falha de sincronização entre a cópia usada para editar e o arquivo de verdade no computador do Silvan (confirmado via `git log`/`git show` direto no repositório - nunca foi um revert de verdade, as 4 seções sempre estiveram no commit `f4bf172`). A partir de agora, qualquer escrita neste arquivo é seguida de uma leitura de confirmação direto do disco (`device_bash` + `git log`/`cat`), não só da resposta de sucesso da ferramenta de commit.

## Criação do ambiente de produção (media-prod) (2026-09-28)

Pedido do Silvan: criar o ambiente de produção. Antes de tocar em infraestrutura, resolvemos as pendências que estavam em aberto (ver seções anteriores) e decidimos dois pontos-chave por pergunta direta ao Silvan: (1) o Render continua sendo a opção escolhida (pesquisa de preço já feita, ver seção "Custo do ambiente de produção" acima); (2) **produção passa a observar um branch separado, `main`, nunca o `dev` direto** - hoje tudo cai em `dev` o tempo todo (inclusive pelo auto-commit da máquina do Silvan), e deixar produção auto-deployando a partir dali levaria qualquer mudança incompleta direto pros clientes reais.

### Branch `main` promovido para o estado atual do `dev`

`main` existia no repositório mas estava parado desde 2026-08-17 (bem atrás do `dev`, 170+ arquivos de diferença). Criei um commit de merge (`git commit-tree`, duas branches-pai: `origin/main` e `origin/dev`) trazendo `main` para o mesmo conteúdo do `dev` de hoje - **sem apagar histórico nenhum** (é um merge de verdade, não um reset/force-push). Esse commit foi criado localmente no repositório do computador do Silvan, mas **não pôde ser enviado ao GitHub por mim** - o ambiente de nuvem onde eu trabalho não tem acesso de rede a `github.com` (mesma restrição de proxy já vista antes ao tentar instalar pacotes Python). **Pendência do Silvan**: rodar, uma única vez, num terminal comum (PowerShell/cmd, fora deste ambiente de sincronização) dentro de `C:\app\media\src`:
```
git push origin main
```
A partir daí, `main` = ponto de partida da produção, e toda promoção futura é: `git checkout main` → `git merge dev` → `git push origin main` (documentado como comentário no próprio `render.yaml`).

### `render.yaml` atualizado com os recursos de produção

O arquivo (que já descrevia `media-dev`/`media-dev-db`) ganhou dois recursos novos, para serem criados de uma vez via "Blueprint" no painel do Render (mesmo fluxo já usado para criar o `media-dev`):
- **`media-prod`** (web service) - branch `main`, plano **Starter** (pago, ~US$7/mês), `autoDeploy: true` (mas só dispara com push em `main`, que só acontece quando o Silvan promove de propósito). Mesmo `buildCommand`/`startCommand` do `media-dev`.
- **`media-prod-db`** (Postgres) - plano **Starter** (pago, ~US$19/mês, com backup automático - diferente do plano free do `media-dev-db`, que não tem backup e apaga sozinho em 30 dias).

Comentários extensos foram deixados no próprio `render.yaml` (não repetidos aqui) cobrindo: (a) o aviso sobre a conta padrão do dono (`dono@plataforma.com`/`123456`) nascer automaticamente no primeiro deploy de um banco vazio (`app.models`/`migrar_banco.py`) - **trocar a senha imediatamente** depois do primeiro login em produção; (b) quais variáveis de ambiente podem ser reaproveitadas do `media-dev` (chaves de IA) e quais devem ser **próprias de produção**, nunca copiadas (WhatsApp Meta - número de telefone separado do número de teste; Mercado Pago - token de produção de verdade, não o sandbox bloqueado; VAPID - par de chaves novo, gerado com `gerar_chaves_vapid.py`); (c) o que falta configurar fora deste arquivo (domínio customizado `media.med.br` + registro DNS, no painel do Render).

### Pendências para o Silvan (nesta ordem)

1. `git push origin main` (ver acima - obrigatório antes de qualquer coisa no Render, senão o Blueprint não encontra o branch).
2. No painel do Render: "New" → "Blueprint", apontar pro repositório - o Render deve propor os 4 recursos (2 já existentes, 2 novos: `media-prod`/`media-prod-db`). Confirmar os planos propostos batem com Starter (~US$26/mês somando os dois) antes de criar.
3. Preencher as variáveis `sync: false` de `media-prod` no painel (ver lista detalhada no fim do `render.yaml`) - decidir antes se o WhatsApp de produção usa um número de telefone Meta separado do `media-dev` (recomendado) ou o mesmo (não recomendado, mistura teste com paciente real).
4. Depois do primeiro deploy: trocar a senha da conta padrão do dono; configurar o domínio `media.med.br` (Settings → Custom Domains no `media-prod`) e o registro DNS correspondente.
5. Mercado Pago (Checkout Pro/Pix) em produção depende de resolver o bloqueio de CSP já registrado (ou usar direto um token de produção real, sem sandbox) - combinado que isso fica pra depois (ver seção "Setup do Mercado Pago").

## Bug real: resposta sobre medicamento não cadastrado foi direto ao paciente sem revisão do médico (2026-09-28)

O Silvan mandou um print do WhatsApp: um paciente perguntou "Posso tomar nimesulida?" e recebeu a resposta da IA (nimesulida não está cadastrada neste preparo + uma orientação genérica sobre anti-inflamatórios) **direto**, sem passar pelo médico. Causa: a aprovação geral (`Grupo.aprovacao_perguntas_paciente`/`Usuario.aprovacao_perguntas_paciente`, ver seção "Parâmetro de aprovação configurável" acima) estava desativada para aquele médico/Grupo - e o código tratava TODA resposta da IA da mesma forma, sem distinguir uma resposta tirada com confiança do preparo cadastrado de uma que é, em parte, conhecimento farmacológico genérico complementar (o próprio `PROMPT_SISTEMA` em `app/ia_preparo.py` já dizia, desde antes, que esse tipo de resposta "já vai passar pela revisão e aprovação do médico" - mas isso nunca foi garantido em código, só presumido).

Perguntei ao Silvan se a correção era simplesmente reativar aquele parâmetro geral. Resposta dele, que define a regra de verdade: **"O que combinamos é que se não achar uma resposta correta, deve ir ao médico para revisar a resposta"** - ou seja, não é sobre o parâmetro geral (que continua servindo pra tudo que É uma resposta confiável do preparo), é sobre esse tipo específico de resposta sempre precisar de revisão, **mesmo com o parâmetro geral desativado**.

### Mecanismo implementado

- Novo marcador em `app/ia_preparo.py`: `MARCADOR_MEDICAMENTO_NAO_CADASTRADO = "MEDICAMENTO_NAO_CADASTRADO_REVISAR"`. O `PROMPT_SISTEMA` foi ajustado para instruir a IA a começar a resposta com esse marcador (numa linha própria) sempre que a regra de "medicamento identificado mas não cadastrado neste preparo" se aplicar (regra que já existia, só ganhou o marcador).
- Nova função `_extrair_marcador_medicamento_nao_cadastrado(texto)` detecta e remove o marcador do começo do texto, devolvendo `(texto_sem_marcador, exige_revisao_bool)`.
- `_perguntar_claude`/`_perguntar_chatgpt`/`_perguntar_gemini` agora devolvem uma tupla de **4** elementos (antes eram 3) - o novo `exige_revisao_medicamento_bool` no final. `_tentar_provedor` repassa isso, agora com **5** elementos (antes 4).
- `responder_com_ia` agrega o sinal: `resultado["exige_revisao_medicamento"]` é `True` quando a resposta que efetivamente compõe o rascunho final (`resultado["final"]`) veio de uma IA que usou o marcador - cobre o caso de uma só IA responder, as duas concordarem, ou divergirem (síntese ou lado a lado).
- `app/routes_paciente.py` (`chat()`) e `app/whatsapp_conversa.py` (`_responder_pergunta`) foram alterados: onde antes só existia `if exige_aprovacao: ... else: aprovar_pergunta_automaticamente(...)`, agora é `if exige_aprovacao or resultado_ia.get("exige_revisao_medicamento"): ...` (chat web) / `if not exige_aprovacao and not resultado_ia.get("exige_revisao_medicamento"): ...` (WhatsApp, mesma lógica invertida) - uma resposta com o marcador NUNCA é aprovada automaticamente, independente do parâmetro geral do médico/Grupo.
- Teste novo: `test_medicamento_nao_cadastrado_revisao.py` - cobre a função pura de extração do marcador, a detecção em `_perguntar_claude` (cliente fake, sem API de verdade), a agregação em `responder_com_ia` (mockando `_tentar_provedor`) e dois testes de ponta a ponta (chat web e WhatsApp) com a aprovação geral desativada, confirmando que a resposta com o marcador fica `aguardando_aprovacao` e uma resposta normal (sem marcador) continua indo direto, como sempre (regressão). `test_ia_sem_sentido.py` também foi ajustado (os mocks de `_tentar_provedor` e as chamadas a `_perguntar_claude`/`_perguntar_chatgpt` precisavam do novo elemento na tupla).

Pendente (pedido do Silvan, "Sim, investigar"): a resposta real do print não trouxe a parte 2 da regra (orientação genérica sobre o medicamento) tão claramente quanto o `PROMPT_SISTEMA` pede - isso é uma questão de qualidade/aderência ao prompt da IA em si (não do mecanismo de aprovação, que já está corrigido), ainda não investigada nesta sessão.

## Ambiente de produção (media-prod) - Blueprint criado no Render (2026-09-28, mais tarde)

Silvan enviou prints confirmando que os passos que dependiam dele (ver seção "Criação do ambiente de produção" acima) avançaram: `git push origin main` foi feito (o commit `0bc4f6d` que criei via `git commit-tree` chegou ao GitHub - `main` agora aparece como `[origin/main]` no repositório), e o Blueprint `media-prod` foi criado no Render a partir do branch `main`, com sync `0bc4f6d` concluído com sucesso.

**Ponto de atenção levantado nos prints, ainda não confirmado**: a tela de criação do Blueprint mostrou "Associate existing services" (pré-selecionado) e uma linha "Associate database media-dev-db with this Blueprint" - isso é esperado, porque o `render.yaml` no branch `main` (promovido do `dev` por completo, ver acima) contém **os 4 recursos** (`media-dev`, `media-dev-db`, `media-prod`, `media-prod-db`), não só os 2 de produção - então o Render, ao ler esse arquivo pelo branch `main`, viu que `media-dev`/`media-dev-db` já existem (donos do Blueprint `media`, no branch `dev`) e ofereceu associá-los também ao Blueprint novo. Pedi ao Silvan para confirmar, na aba "Resources" do Blueprint `media-prod`, se: (a) foi criado um `media-prod-db` de verdade, separado, e (b) o `media-dev`/`media-dev-db` não ficaram "compartilhados" entre os dois Blueprints de um jeito que possa causar conflito de sincronização mais adiante. Ainda sem resposta dele sobre isso - **não considerar o ambiente de produção 100% validado até essa confirmação**.

## Correção do render.yaml do branch main (2026-09-28, mesma sessão) - evitado duplicar o media-dev

Ver seção anterior ("Ambiente de produção (media-prod) - Blueprint criado no Render") - o ponto de atenção levantado se confirmou: o Silvan tentou "Create all as new services" no Blueprint `media-prod` (branch `main`) e o Render mostrou "Create web service **media-dev-s2kt**" - ou seja, `render.yaml` no branch `main` ainda só descrevia o `media-dev`/`media-dev-db` antigos (a adição do `media-prod`/`media-prod-db` só tinha sido feita no `render.yaml` do `dev`, DEPOIS que o `main` já tinha sido promovido via `git commit-tree` - nunca chegou no `main`). O deploy falhou por sorte (limite de "1 banco free por conta"), sem criar nada duplicado - confirmado depois olhando a aba Resources do Blueprint ("No resources managed by this Blueprint").

Correção aplicada:
- `render.yaml` no branch `dev` voltou a descrever SÓ `media-dev`/`media-dev-db` (removido o bloco de `media-prod`/`media-prod-db` que tinha sido adicionado ali por engano nesta mesma sessão, antes de eu perceber que deveria ir só no `main`).
- Um NOVO `render.yaml`, exclusivo do branch `main`, foi criado descrevendo SÓ `media-prod`/`media-prod-db` - com um aviso extenso no topo do arquivo contando essa história, pra nunca mais misturar os dois blocos no mesmo arquivo (nem por engano numa promoção futura via merge).
- Aplicado via `git commit-tree` direto no branch `main` (commit `1da138d`, pai `0bc4f6d`) - sem tocar no branch `dev` (que ficou só com a edição do `render.yaml` local, ainda não comitada nesta hora, esperando o auto-commit da máquina do Silvan).
- **Pendência do Silvan**: rodar `git push origin main` de novo (mesma limitação de rede de sempre - este ambiente não alcança o GitHub) para essa correção chegar ao repositório remoto.
- Depois do push: Silvan já tinha desconectado (Disconnect Blueprint) o `media-prod` que só apontava pro `media-dev`/`media-dev-db` antigos, então o próximo passo é recriar o Blueprint de novo (New → Blueprint → branch `main`) - com o `render.yaml` corrigido, a tela NÃO deve mais perguntar "associate/create" (nenhum recurso chamado `media-prod`/`media-prod-db` existe ainda), deve criar os dois direto.

## Plano "starter" do Postgres não é mais aceito para banco novo (2026-09-28, mesma sessão) - corrigido para "basic-1gb"

Depois da correção acima (`render.yaml` separado por branch, commit `1da138d`), o Silvan confirmou por print que `git push origin main` funcionou (`0bc4f6d..1da138d main -> main`, chegou no GitHub). Mas ao tentar criar o Blueprint de novo no Render, apareceu um erro NOVO e diferente, antes de qualquer recurso ser criado:

> A Blueprint file was found, but there was an issue. databases[0].plan Legacy Postgres plans, including 'starter', are no longer supported for new databases. Update your database instance is a new plan in your render.yaml

Ou seja: o valor `plan: starter` que usei em `databases[0]` (`media-prod-db`) é um nome de plano LEGADO do Postgres, que o Render não aceita mais para bancos **novos** (só continua valendo para bancos já existentes, como o `media-dev-db`, que foi criado antes dessa mudança - por isso ele nunca deu esse erro). Pesquisei a documentação/pricing atual do Render para confirmar o nome novo antes de aplicar:
- Planos pagos atuais do Postgres: `basic-256mb` (US\$6/mês), `basic-1gb` (US\$19/mês, 0.5 CPU/1GB RAM), `basic-4gb` (US\$55/mês), `pro-4gb` em diante.
- `basic-1gb` é o equivalente direto do antigo "starter" (mesmo preço, ~US\$19/mês) - é esse o valor correto para o `media-prod-db`.
- **Importante**: esse problema é só no plano do BANCO (`databases[].plan`). O plano do web service `media-prod` (`services[].plan: starter`) é outra coisa (planos de web service não mudaram de nome) e continua `starter` sem problema.

Correção aplicada (mesma técnica de sempre - `git commit-tree` direto no branch `main`, sem tocar no `dev`):
- `databases[0].plan` no `render.yaml` do `main` mudou de `starter` para `basic-1gb`.
- Commit `4f9cc6f` (pai `1da138d`) aplicado direto no branch `main` via git plumbing (`GIT_INDEX_FILE` + `read-tree`/`hash-object`/`update-index`/`write-tree`/`commit-tree`/`branch -f`). Confirmado com `git show main:render.yaml` que o `main` agora tem `plan: basic-1gb` na linha do banco. Branch `dev` (checked out, com as edições pendentes de sempre) não foi tocado - confirmado com `git branch --show-current` (continua `dev`) e `git status --short`.
- **Pendência do Silvan**: rodar `git push origin main` de novo (este ambiente não alcança o GitHub) para essa correção chegar ao repositório remoto, e então tentar criar o Blueprint `media-prod` de novo (New → Blueprint → branch `main`). Se aparecer qualquer outro erro de validação do `render.yaml`, mandar o print antes de clicar em qualquer botão de criar/confirmar.

## Primeiro deploy do media-prod falhou: INSERT do dono sem aprovacao_perguntas_paciente/ciclo_licenca (2026-09-28, mesma sessão)

Depois da correção do plano do Postgres (`basic-1gb`, commit `4f9cc6f`), o Blueprint `media-prod` finalmente criou os recursos como novos e separados (confirmado por print da tela "Specified configurations": `Create database media-prod-db (Basic-1gb)` e `Create web service media-prod (Starter)`, sem nenhuma menção a `media-dev`). Mas o deploy do serviço `media-prod` falhou (`Failed`, ver print dos Logs) com:

```
psycopg.errors.NotNullViolation: null value in column "aprovacao_perguntas_paciente" of relation "usuarios" violates not-null constraint
```

**Causa**: mesmo bug que já tinha sido corrigido antes para `licenca_status` (ver comentário original em `migrar_banco.py`, 2026-09-04) - o trecho que recria a conta padrão do dono (`dono@plataforma.com` / `123456`, só roda quando a base não tem NENHUM usuário tipo `dono`) faz um INSERT em SQL puro, que não passa pelo SQLAlchemy/ORM. Colunas `NOT NULL` cujo valor padrão só existe do lado do Python (`default=...` no `db.Column`, sem `server_default`) não recebem esse valor automaticamente nesse INSERT. Isso só se manifesta na primeira vez que esse trecho roda contra um banco **novo e vazio** (é exatamente o caso do `media-prod-db`, recém-criado - o `media-dev-db` nunca passou por isso porque a conta do dono já existia lá de antes dessas colunas terem sido adicionadas).

Corrigido em `migrar_banco.py` (INSERT do dono): adicionadas as colunas que faltavam, com o valor equivalente ao default do Python:
- `aprovacao_perguntas_paciente` → `TRUE` (era a que estava causando a falha).
- `ciclo_licenca` → `'mensal'` - revisei o modelo `Usuario` inteiro procurando outras colunas no mesmo caso (NOT NULL + default só em Python) e encontrei essa segunda, que ainda não tinha dado erro por sorte (ordem das colunas/momento em que foi adicionada), mas ia quebrar do mesmo jeito na próxima vez que esse INSERT rodasse contra um banco vazio. Corrigida na mesma passada.

Aplicado:
- No branch `dev`: edição direta no working tree (arquivo `migrar_banco.py`) - vai para o próximo auto-commit da sua máquina, igual às outras edições pendentes.
- No branch `main`: commit `d9adfd4` (pai `4f9cc6f`) aplicado via git plumbing, sem tocar no `dev`.
- **Pendência do Silvan**: `git push origin main` de novo, depois no Render: abra o serviço `media-prod` → "Deploys" → "Manual Deploy" (ou "Redeploy" no deploy mais recente) apontando pro commit `d9adfd4` assim que ele chegar no GitHub. Não precisa recriar o Blueprint - os recursos (`media-prod`/`media-prod-db`) já existem, só o deploy do app falhou.
- Se o deploy passar dessa vez mas falhar em outro ponto (ex.: outra coluna NOT NULL nesse mesmo INSERT, ou variável de ambiente faltando), mandar o print do Log de novo antes de tentar de novo.
- **Confirmado (2026-09-28, mesma sessão)**: o commit `d9adfd4` chegou no GitHub via Auto-Deploy e o deploy do `media-prod` teve sucesso ("Deploy succeeded", print da tela de Deploys). Ambiente de produção está no ar por baixo (https://media-prod.onrender.com).
- **Domínio customizado media.med.br configurado (2026-09-28, mesma sessão)**: no Cloudflare (DNS do domínio media.med.br), havia registros CNAME antigos de uma infraestrutura anterior em Elastic Beanstalk (`www.media.med.br` -> `media-prod.eba-d7jsjrna.sa-east-1.elasticbeanstalk.com`) - editados para apontar pro Render (`media-prod.onrender.com`), e criado um novo registro CNAME pra raiz (`media.med.br` -> `media-prod.onrender.com`), ambos com Proxy status "DNS only" (nuvem cinza - proxy do Cloudflare desligado, pra não interferir na emissão do certificado SSL automático do Render). Note: `qa.media.med.br` ainda aponta pro Elastic Beanstalk antigo (`media-qa.eba-...`) - não foi tocado, é outro ambiente, fora do escopo desta sessão. No painel do Render (media-prod > Settings > Custom Domains), os dois domínios (`media.med.br` e `www.media.med.br`, que redireciona pro primeiro) aparecem como "Verified" e "Certificate Issued" - domínio customizado 100% funcional.
- Gerado também um par de chaves VAPID NOVO e exclusivo de produção (não reaproveitado do media-dev, conforme já estava planejado) - como o pacote `py_vapid` não pôde ser instalado no ambiente usado nesta sessão (sem acesso à internet), gerei o par equivalente diretamente com a biblioteca `cryptography` (mesma curva EC P-256/ES256 e mesma codificação base64url que `gerar_chaves_vapid.py` produziria) - funcionalmente idêntico pro `pywebpush`/navegador.
- `VAPID_CLAIM_EMAIL` já foi definido pelo Silvan direto no painel do Render (2026-09-28): `mailto:silmaroli@gmail.com`.
- **WhatsApp de produção ativado, reaproveitando o mesmo App/número do media-dev (2026-09-28, decisão explícita do Silvan)**: Silvan não tem outro número de telefone disponível agora, então decidiu (por ora) usar o MESMO App Meta e MESMO número que o media-dev usa, entendendo o trade-off - o webhook é configurado por App (Meta), não por número, então só uma URL de callback pode estar ativa por vez. Escolhido deixar ativo só em produção. Alterado em developers.facebook.com > App "Media" > Casos de uso > Conectar no WhatsApp > Configuração básica > Ferramentas > Configurar webhooks: URL de callback trocada de `https://media-dev.onrender.com/whatsapp/webhook` para `https://media.med.br/whatsapp/webhook` (mesmo Verify Token de sempre, reutilizado). Verificação passou ("Configurar webhooks" com check verde) e o campo `messages" continua "Assinado" (confirmado por print). **Efeito colateral esperado**: o media-dev PAROU de receber mensagens de WhatsApp a partir de agora (o número físico dele é o mesmo, mas o webhook não aponta mais pra lá) - isso é esperado e aceito pelo Silvan, não é bug. Quando ele comprar/conseguir um número de telefone dedicado pro dev, aí sim vale criar um App Meta separado pro dev (ver seção anterior "Vamos mudar o número do WhatsApp para produção" desta mesma sessão, no chat, pra detalhes do motivo de precisar de App separado) - inclusive a Meta oferece um número de teste GRÁTIS automaticamente dentro de um App novo (limitado a 5 destinatários verificados manualmente), útil pra esse caso futuro.
- Ainda faltam, antes de considerar 100% pronto para uso real: as demais variáveis `sync: false` que ainda não foram preenchidas (Silvan disse que já fez as chaves de IA; confirmar quais do WHATSAPP_META_*/MERCADOPAGO_*/APP_URL_PUBLICA continuam iguais ao media-dev - decisão consciente por ora, ver riscos discutidos no chat: Mercado Pago compartilhado entre dev/prod tem o mesmo problema de webhook único, e importa saber se o token é de sandbox ou de produção real), e trocar a senha padrão do dono (dono@plataforma.com / 123456) assim que fizer o primeiro login.

## Removida a opção "Usar IA para extrair" do popup de importar PDF (2026-09-29, decisão do Silvan)

Pedido do Silvan: a extração de modelo de preparo a partir de PDF deve **sempre** usar IA, sem a opção de desmarcar e extrair localmente no navegador (via pdfjs, sem custo) que existia no popup "Importar de um PDF" (`app/templates/medico/_importar_preparo_pdf.html`, reaproveitado tanto na tela do médico no computador quanto no menu reduzido do celular).

Removido:
- O checkbox "Usar IA para extrair (recomendado — entende melhor o texto)" e o texto de ajuda embaixo dele.
- O campo oculto `texto_extraido_cliente` e toda a lógica JS que dependia dele (carregamento do pdf.js via CDN, extração de texto do PDF no navegador, toggle de visibilidade do checkbox por extensão de arquivo).
- Simplificado o `submit` do formulário: agora sempre manda o PDF puro pro servidor, sempre com `mostrar_progresso_ia=1` (streaming mostrando qual provedor de IA - Gemini/ChatGPT/Claude - está sendo tentado).

Não removido (server-side, `app/routes_medico.py`, rota `preparo_modelos_importar_xlsx`): o código que lê `request.form.get("texto_extraido_cliente")` e, se vier preenchido, pula a IA e usa extração heurística direto - ficou como código morto inofensivo, porque o formulário nunca mais envia esse campo. Não removi esse trecho do servidor agora (só o caminho que o levava a ser usado, no frontend) - decisão de não tocar em código server-side sem necessidade nesta rodada; pode ser limpo numa próxima passada se quiser.

Também não afetado: o fallback automático e silencioso que já existia no servidor para quando a IA falha ou não está configurada (`extrair_sugestao_de_pdf`, heurística por regex sobre o PDF original) - esse continua ativo como rede de segurança, só não é mais uma opção que a pessoa escolhe manualmente na tela.

Nenhum teste automatizado referenciava o checkbox removido ou o campo `texto_extraido_cliente` (`grep` não achou nada em `test_*.py`), então nenhum teste precisou ser ajustado.

Aplicado no `dev` (working tree, aguardando auto-commit do Silvan) E promovido pro `main` (commit `7429506`, pai `d9adfd4`, aplicado via git plumbing sem tocar no `dev`) a pedido do Silvan, na mesma sessão - já vale pro `media-prod` assim que ele der `git push origin main` de novo.

## Bug do medicamento não cadastrado (Task A) reproduzido em PRODUÇÃO - correção nunca tinha chegado no main (2026-09-29)

Silvan reportou (print do WhatsApp) que o MESMO bug documentado antes ("Bug real: resposta sobre medicamento não cadastrado foi direto ao paciente sem revisão do médico", 2026-09-28) aconteceu de novo, agora no `media-prod`: pergunta sobre anti-inflamatórios (medicamento/classe não cadastrada no preparo) recebeu resposta genérica da IA direto no paciente, sem passar pelo médico.

**Causa raiz**: a correção original (marcador `MEDICAMENTO_NAO_CADASTRADO_REVISAR` + campo `exige_revisao_medicamento`, commit `792b9b6` "Ultimas atualizacoes" no `dev`) nunca tinha sido promovida pro `main` - o `main` foi criado (commit `0bc4f6d`) a partir de uma foto do `dev` de ANTES desse commit, e nenhuma promoção de código de app/ aconteceu depois disso (só correções de infraestrutura - render.yaml, migrar_banco.py, importar PDF). Ou seja, o `media-prod` roda sem essa proteção desde que foi criado.

**Corrigido**: confirmado com `git log main..dev -- app/ia_preparo.py app/routes_paciente.py app/whatsapp_conversa.py` que existe exatamente UM commit de diferença (`792b9b6`) pra esses 3 arquivos, e o diff inteiro é só essa correção (nada mais misturado) - promovido pro `main` via git plumbing (mesmo padrão de sempre: `GIT_INDEX_FILE`, sem tocar no `dev`), commit `d206a66` (pai `7429506`).

**Pendência do Silvan**: `git push origin main` de novo. Depois disso, o `media-prod` vai fazer o deploy automático com a correção - reteste a mesma pergunta (algo sobre um medicamento/classe não cadastrada no preparo específico) pra confirmar que agora vai pra fila de aprovação do médico mesmo com a aprovação geral desativada.

**Alerta pra próximas promoções**: como o `main` foi criado a partir de uma foto antiga do `dev` e desde então só recebeu patches pontuais (não merges completos), é fácil outras correções feitas há mais tempo no `dev` também estarem faltando no `main` sem ninguém notar - **antes de considerar qualquer funcionalidade "certamente funcionando" em produção, vale checar com \`git log main..dev -- <arquivo>\` se o arquivo relevante realmente foi promovido**. Fica como lição desta sessão: talvez valha a pena, numa próxima janela de manutenção, fazer uma promoção completa e deliberada de todo o \`app/\`, \`templates/\` etc. de \`dev\` pra \`main\` (nunca do \`render.yaml\`), pra eliminar esse tipo de gap de uma vez, em vez de ir promovendo arquivo por arquivo conforme os bugs aparecem.

## Edição e exclusão em "Base de conhecimento" e "Últimas respondidas" (2026-09-29, pedido do Silvan)

Pedido do Silvan: "As telas de base de conhecimento e últimas respondidas devem permitir editar e excluir uma resposta." Nenhuma das duas telas tinha esses botões antes (só criação manual, no caso da base de conhecimento).

**Base de conhecimento (`app/routes_medico.py`, `app/templates/medico/faq_lista.html`/`faq_form.html`)**:
- Novas rotas `medico.faq_editar` (`GET`/`POST /faq/<id>/editar`) e `medico.faq_excluir` (`POST /faq/<id>/excluir`).
- Nova função auxiliar `_faq_query_do_usuario_atual()` reaproveitando o filtro de escopo (`filtro_escopo_atual`) já usado em outras rotas, e restringindo médico a itens dos seus próprios exames (via join com `Exame`, mesma lógica de `medico_id`/`medicos_extra` usada em outros pontos do arquivo) - secretária/dono continuam vendo tudo do escopo normal.
- `faq_form.html` agora serve tanto criação quanto edição (variável opcional `item`): ao editar, o campo Exame/filial fica travado (somente leitura) - decisão deliberada pra não reabrir a lógica de re-escopo só pra corrigir texto; quem precisar trocar o exame de um item tem que excluir e recriar.
- `faq_lista.html`: nova coluna "Ações" com botão Editar e botão Excluir (com `confirm()` de JS antes de excluir).

**Últimas respondidas (`app/routes_medico.py`, `app/templates/medico/perguntas_respondidas.html`, novo `pergunta_respondida_form.html`)**:
- Novas rotas `medico.pergunta_respondida_editar` (`GET`/`POST /perguntas/respondidas/<id>/editar`) e `medico.pergunta_respondida_excluir` (`POST /perguntas/respondidas/<id>/excluir`), restritas a perguntas com `status == "respondida"`.
- Nova função auxiliar `_pergunta_respondida_da_permissao(pergunta_id)`: aplica o mesmo filtro de escopo e a mesma checagem de permissão já usada em `perguntas_responder()` (médico só pode agir sobre pergunta do seu próprio exame, ou pergunta geral se tiver `perm_pacientes`).
- **Decisão de design importante**: como toda resposta manual de pergunta pendente também cria automaticamente um item na base de conhecimento da IA (`FaqItem`, pra reaproveitar a resposta em perguntas idênticas futuras - ver `perguntas_responder()`/`aprovar_pergunta_automaticamente`), editar ou excluir uma "respondida" aqui também sincroniza (atualiza ou remove) o `FaqItem` correspondente (mesma pergunta + exame + grupo + criado_por) via nova função `_sincronizar_faq_da_pergunta_respondida()`. Isso evita que uma correção fique só cosmética no histórico enquanto a IA continua servindo a resposta errada pra próxima pessoa que perguntar a mesma coisa.
- `perguntas_respondidas.html`: nova coluna "Ações" com Editar/Excluir (mesmo padrão visual da base de conhecimento), `colspan` do "Nenhuma respondida ainda." ajustado de 6/7 pra 7/8.
- Novo template `pergunta_respondida_form.html`: mostra paciente/exame/data como somente leitura, e pergunta/resposta como editáveis.

Todas as rotas/funções novas verificadas com `python3 -c "import ast; ast.parse(...)"` (sintaxe OK) e todos os 4 arquivos de template/rota relidos do disco pra confirmar que as edições foram aplicadas como esperado.

Aplicado só no `dev` (working tree, aguardando auto-commit do Silvan) - **ainda NÃO promovido pro `main`/`media-prod`**, aguardando confirmação do Silvan (mesmo padrão das últimas mudanças desta sessão: só promover depois de um "pode aplicar" explícito).

## Mudança de processo: promoção pro main agora é via Pull Request (2026-09-29, decisão do Silvan)

A partir de agora, o fluxo de trabalho muda:

- **Eu (assistente) só comito na branch `dev`** - nunca mais direto na `main` via as manobras de git plumbing usadas antes nesta sessão (commits `4f9cc6f`, `d9adfd4`, `7429506`, `d206a66` foram os últimos feitos assim; esse padrão está descontinuado a partir de agora).
- **A passagem `dev` → `main` passa a ser via pull request no GitHub**, comparando a branch `dev` inteira contra a `main` (não branches de promoção seletiva/cherry-pick) - decisão explícita do Silvan diante das duas opções apresentadas.
- **Motivo técnico pra eu não poder abrir esse PR nem dar `push` sozinho**: nem o sandbox de nuvem nem a ponte com o computador do Silvan (`device_bash`) têm acesso ao GitHub (`git push`/`git ls-remote` retornam 403 do proxy) - confirmado nesta sessão. Então quem precisa dar `git push` e abrir o PR no GitHub é o próprio Silvan.
- Isso também esclarece de vez a separação de responsabilidades no `dev`: o `dev` nunca é comitado por mim OU pelo assistente diretamente - só é editado (working tree) e o `auto_commit_push.bat` (rodando periodicamente pelo Agendador de Tarefas do Windows na máquina do Silvan) é quem comita e publica de fato, sempre na branch `dev`, nunca na `main`/`qualidade` (ver comentários do próprio script).
- **Atenção pra próxima sessão/assistente**: não usar mais o padrão de `GIT_INDEX_FILE`/`commit-tree`/`branch -f main` documentado em sessões anteriores para alterar a `main` diretamente. Qualquer mudança destinada à `main` deve ficar pronta e comitada só no `dev`, e a promoção em si (`git push` + abrir o PR no GitHub) é responsabilidade do Silvan.

## Primeiro pull request dev -> main aberto e mesclado com sucesso (2026-09-29)

Depois da mudança de processo (ver seção anterior), o Silvan abriu e mesclou o primeiro PR seguindo o novo fluxo: **PR #5 "Correcoes da dev"**, comparando `main` (base) `<- dev` (compare), no GitHub (`github.com/silmaroli-arch/media/pull/5`).

- Continha os 2 commits que só existiam no `dev` até então (`792b9b6` "Ultimas atualizacoes" e `9484c88` "Auto-commit: sincronizacao automatica" - esse último já trazia a funcionalidade de editar/excluir na base de conhecimento e nas últimas respondidas, documentada na seção anterior).
- Deu conflito, como esperado, só no `render.yaml` - motivo: a partir de 2026-09-28 os `render.yaml` de `dev` e `main` descrevem ambientes totalmente separados e não devem se misturar nunca (`dev` só descreve media-dev/media-dev-db; `main` só media-prod/media-prod-db). Resolvido substituindo o conteúdo do arquivo, no editor de conflito do próprio GitHub, pelo texto exato que já estava na `main` (nada mudou nesse arquivo específico) - confirmado visualmente pelo Silvan na aba "Files changed" antes de mesclar.
- O merge criou primeiro um commit de resolução na branch `dev` (`890edb4`, "Merge branch 'main' into dev" - fluxo padrão do editor de conflitos do GitHub), e depois o merge de verdade pra `main` (commit `6287158`).
- **Atenção**: depois de mesclar, o GitHub ofereceu o botão "Delete branch" (dev) - isso é o comportamento padrão do GitHub para qualquer PR mesclado, mas NÃO se aplica aqui - o `dev` é o branch de trabalho permanente (recebe o auto-commit da máquina do Silvan o tempo todo) e nunca deve ser apagado. O Silvan foi avisado e não clicou.

A partir de agora, esse é o fluxo oficial de promoção: assistente só comita/edita no `dev` -> Silvan abre PR (base: main, compare: dev) no GitHub -> resolve conflito em `render.yaml` (sempre mantendo a versão da própria `main`, nunca misturando) -> mescla.

## Elastic Beanstalk abandonado de vez - workflow do GitHub Actions removido (2026-09-29)

Depois do primeiro deploy de produção via Render (PR #5), reparamos que o workflow antigo `.github/workflows/deploy.yml` ("Deploy no Elastic Beanstalk") continuava disparando a cada push em `main`/`qualidade` e falhando (X vermelho no GitHub Actions) - ele tentava publicar num ambiente EB de produção separado (também chamado "media-prod", mas na AWS, não no Render) e num ambiente "qualidade"/QA.

Confirmado com o Silvan: **o ambiente `qa`/`qualidade` não vai mais existir**, e **o ambiente de produção antigo no Elastic Beanstalk também está abandonado** - a produção real agora é o `media-prod` do Render (DNS de `media.med.br` já aponta pra lá desde a seção "Domínio customizado" mais acima). Ou seja, o Elastic Beanstalk não serve mais nada em nenhum dos dois branches que esse workflow observava.

**Removido** o arquivo `.github/workflows/deploy.yml` inteiro (working tree do `dev`, aguardando auto-commit) - sem esse arquivo, o GitHub Actions simplesmente não dispara mais nada em nenhum branch, parando de gerar erro cosmético a cada push. Isso ainda precisa ser promovido pro `main` no próximo PR (`dev` → `main`), do jeito já estabelecido - até lá, pushes em `main` ainda vão mostrar a falha antiga no Actions (inofensiva, só ruído) até esse PR acontecer.

Nada relacionado ao Render (nem `media-dev` nem `media-prod`) é afetado por essa remoção - o Render nunca dependeu desse workflow, ele observa o repositório diretamente.

**Ambientes AWS Elastic Beanstalk sendo apagados (2026-09-29)**: Silvan reportou que os ambientes na AWS estavam gerando custo. Localizados os 3 ambientes na região **América do Sul (São Paulo) / sa-east-1** (não apareciam na região padrão us-east-1/Norte da Virgínia): `media-dev`, `media-prod` (estava "Degraded") e `media-qa`. Confirmado que nenhum dos 3 está em uso (produção real é o Render, dev real é o `media-dev` do Render, QA abandonado). Encerramento dos 3 iniciado pelo Silvan no console AWS - status "No Data"/encerrando confirmado.

**Bancos RDS órfãos também excluídos**: verificado o console RDS (mesma região sa-east-1) e encontrados 2 bancos PostgreSQL que sobraram dos ambientes EB, ambos com status "Inaccessible" (esperado, pois os ambientes que os usavam já estavam sendo encerrados): `database-1` e `media-prod-db`. Confirmado com o Silvan que nenhum outro sistema usa esses bancos (produção e dev do Media/MedIA usam os bancos gerenciados pelo próprio Render: `media-prod-db`/`media-dev-db` do Render, que são recursos totalmente separados, apesar do nome parecido). Os dois foram excluídos via console RDS (sem snapshot final, já que não serão usados de novo) - exclusão CONCLUÍDA e confirmada (lista de bancos de dados voltou a mostrar "(0)", vazia).

Com isso, a decomissão da AWS Elastic Beanstalk está completa: 3 ambientes (`media-dev`, `media-prod`, `media-qa`) + 2 bancos RDS órfãos (`database-1`, `media-prod-db`) todos em processo de exclusão. Nenhum outro recurso AWS conhecido está associado a esse setup antigo - se aparecer alguma cobrança inesperada da AWS no próximo ciclo de faturamento, vale checar Elastic Load Balancers, Auto Scaling Groups ou S3 buckets que o EB também costuma criar por trás dos panos (normalmente excluídos automaticamente junto com o ambiente, mas vale confirmar).

## Workflow do GitHub Actions para abrir o PR de promoção (2026-09-29, pedido do Silvan)

Depois da dificuldade encontrada pra abrir manualmente o primeiro PR dev→main (base/compare invertidos, botão "Create pull request" difícil de achar no navegador do celular), o Silvan pediu um jeito mais simples de abrir esse PR daqui pra frente.

Criado `.github/workflows/abrir_pr_promocao.yml` (working tree do `dev`, aguardando auto-commit). Características:

- **Disparo manual apenas** (`workflow_dispatch`) - decisão explícita do Silvan entre isso e disparo automático a cada push no `dev`. Ele decide quando promover; o workflow só facilita a abertura do PR.
- Fica na aba **Actions** do GitHub > "Abrir PR de promoção (dev -> main)" > botão **"Run workflow"**.
- **Só abre (ou reaproveita, se já existir) o PR comparando `main` (base) <- `dev` (compare)** - nunca mescla sozinho. A revisão, a resolução de conflito no `render.yaml` (sempre mantendo a versão da própria `main` - ver aviso de sempre) e o clique final em "Merge pull request" continuam manuais.
- Se não houver nenhuma diferença real entre `dev` e `main` (fora do `render.yaml`, que nunca deve ser promovido), o workflow não faz nada, evitando abrir um PR vazio.
- Se já existir um PR aberto dessa promoção, só informa o número/URL dele em vez de duplicar.

Verificado antes de comitar: YAML validado com `python3 -c "import yaml; yaml.safe_load(...)"`, e o script de shell dentro do `run:` validado à parte com `bash -n` (sintaxe OK) - havia um bug real na primeira versão (uma string de várias linhas dentro do `--body` quebrou a indentação do bloco YAML e virou uma chave solta no arquivo), corrigido reescrevendo o corpo do PR como uma única linha com `$'...\n...'` (aspas ANSI-C do bash, que interpretam `\n` como quebra de linha de verdade sem quebrar a estrutura do YAML).

**Pendência**: como o `workflow_dispatch` só aparece no botão "Run workflow" da aba Actions quando o arquivo do workflow existe no branch padrão do repositório, pode ser necessário que esse arquivo também chegue à `main` (no próximo PR de promoção) para o botão aparecer de forma confiável - se não aparecer assim que o auto-commit subir isso pro `dev`, avisar para investigarmos.

## Novo app do WhatsApp para o ambiente dev (2026-09-29, pedido do Silvan)

Pedido do Silvan: "Vamos montar o app do whatsapp para o ambiente dev. Lembrando que deveremos utilizar um número que o whatsapp oferece" - até então o `media-dev` reutilizava o mesmo número/App de produção do WhatsApp, o que não é ideal pra testes.

**Criado no Meta for Developers/Business Manager (portfólio "Silmaroli obras")**:
- App novo: **media-dev** (App ID `1528908272594379`).
- Número de teste gratuito reivindicado em "Etapa 1. Experimente": **+1 (555) 176-8599**, Phone Number ID **1267356273137404**, WhatsApp Business Account ID **1626458592554109** ("Test WhatsApp Business Account").
- Destinatário de teste verificado: **+55 27 99876-6702** - mensagem de teste enviada e recebida com sucesso.
- App Secret do `media-dev` já revelado pelo Silvan em "Configurações do app > Básico" (valor não compartilhado no chat, por política de privacidade).
- O usuário do sistema já existente **API_integracao_whatsapp** (ID `61594309139062`, que já é Admin/acesso total no App "Media" e na WABA "Silmaroli" de produção) foi **também** atribuído com acesso total:
  - Ao App **media-dev** (via "Apps" > `media-dev` > "Atribuir pessoas").
  - À conta **Test WhatsApp Business Account** (via "Contas do WhatsApp" > selecionar a conta > "Atribuir pessoas" > marcar "Acesso total > Tudo" > "Atribuir").
  Isso evita criar um segundo usuário do sistema só pra dev - o mesmo usuário agora gerencia produção e dev sem conflito, já que os ativos (App e WABA) são completamente separados entre os dois ambientes.

**Task #4 concluída**: token de acesso permanente gerado a partir da página do usuário do sistema "API_integracao_whatsapp" (botão "Gerar token", app `media-dev`, permissões `whatsapp_business_messaging` + `whatsapp_business_management`). Valor do token não compartilhado no chat, por política de privacidade - o Silvan guardou por conta própria. Nesse ponto, o `media-dev` já tem todos os 4 dados necessários: Phone Number ID (`1267356273137404`), WABA ID (`1626458592554109`), App Secret e Access Token permanente.

**Task #6 concluída**: as 4 variáveis de ambiente do serviço `media-dev` no Render foram atualizadas com os valores do novo app/número de dev: `WHATSAPP_META_ACCESS_TOKEN` (token permanente do usuário do sistema, escopado ao app `media-dev`), `WHATSAPP_META_APP_SECRET` (do app `media-dev`), `WHATSAPP_META_PHONE_NUMBER_ID` (`1267356273137404`) e `WHATSAPP_META_VERIFY_TOKEN` (valor escolhido: `media_dev_wh_2026`). As variáveis `WHATSAPP_META_TEMPLATE_*` não foram alteradas.

**Task #5 concluída**: webhook do `media-dev` configurado no Meta (App `media-dev` > WhatsApp > Configuração básica > Etapa 2) - URL de callback `https://media-dev.onrender.com/whatsapp/webhook`, Verify Token `media_dev_wh_2026` (mesmo valor salvo no Render). Primeira tentativa de verificação falhou ("Não foi possível validar a URL de callback") porque o deploy do Render com as novas variáveis ainda não tinha concluído / o serviço free tier estava dormindo - após aguardar o deploy ficar "Live" e acessar a URL raiz pra acordar o serviço, a verificação passou na segunda tentativa. Campo de webhook `messages` inscrito.

**Task #7 concluída - teste ponta a ponta com sucesso**: mensagem real enviada pelo WhatsApp do Silvan para o número de teste `+1 (555) 176-8599`, e o backend do `media-dev` (Render) respondeu automaticamente pedindo o CPF - fluxo real do Media/MedIA funcionando de ponta a ponta no ambiente de teste, isolado da produção.

**Problema encontrado e resolvido no caminho**: a primeira tentativa de mensagem real não gerou resposta. Diagnóstico passo a passo:
- Logs do Render (`media-dev`) só mostravam o `GET /whatsapp/webhook` da verificação inicial - nenhum `POST` da mensagem real.
- Confirmado que o campo `messages` estava "Assinado" na configuração do app ("Campos do webhook").
- Usado o botão "Teste" ao lado do campo `messages` (Meta manda um payload de exemplo direto pro servidor) - chegou certinho no Render (`POST /whatsapp/webhook` 200, user-agent `facebookexternalua`). Isso confirmou que a URL/token do webhook e o backend estavam OK.
- **Causa raiz**: a "Test WhatsApp Business Account" (WABA, ID `1626458592554109`) não estava de fato inscrita para repassar mensagens reais ao app `media-dev` - isso é uma etapa separada da configuração de URL/token do webhook e da assinatura de campos, e não é feita automaticamente ao reivindicar o número de teste.
- **Correção**: usado o Graph API Explorer (developers.facebook.com/tools/explorer), com o app `media-dev` selecionado e um token de usuário com as permissões `whatsapp_business_management`/`whatsapp_business_messaging`, fazendo uma chamada `POST 1626458592554109/subscribed_apps` - retornou `{"success": true}`. Depois disso, a mensagem real passou a chegar no webhook normalmente.
- **Nota para o futuro**: se algum dia for preciso repetir esse processo pra um novo número/WABA (produção ou outro ambiente de teste), lembrar desse passo de inscrição via `POST /{waba-id}/subscribed_apps` - é fácil esquecer porque o app-level "Teste" do campo webhook funciona mesmo sem essa inscrição, mascarando o problema.

**Setup do WhatsApp para o `media-dev` está completo** - as 7 tasks da lista de configuração (criar app, número de teste, destinatário verificado, credenciais/token permanente, webhook, variáveis no Render, teste ponta a ponta) foram concluídas.


## Bug corrigido: erro 500 ao excluir médico/secretária (IntegrityError) (2026-09-29)

Silvan reportou "Internal Server Error" ao tentar excluir a conta de um médico na área do dono (`dev.media.med.br`), rota `POST /dono/usuarios/<id>/excluir`. Log do Render mostrou um `IntegrityError` do SQLAlchemy.

**Duas causas raiz distintas encontradas** (a segunda só apareceu depois de corrigir a primeira e testar de novo - o traceback completo do Render, obtido depois, apontou pra ela):

1. `app/exclusao_usuario.py` (`excluir_usuario_e_dados()`) apaga/desvincula manualmente cada tabela que referencia `usuarios.id` antes de apagar a própria conta - mas dois modelos criados depois da última atualização dessa função nunca foram incluídos: `MensagemSuporte` ("Fale com a gente", 2026-09-25) e `Notificacao`. Ambos têm `usuario_id` como `nullable=False` apontando para `usuarios.id`.

2. **Causa real do erro que o Silvan reproduziu**: traceback completo do Render mostrou `psycopg2.errors.ForeignKeyViolation: update or delete on table "agendamentos" violates foreign key constraint "chat_mensagens_agendamento_id_fkey" on table "chat_mensagens"` - `ChatMensagem` e `ConversaWhatsapp` têm uma coluna `agendamento_id` (separada de `exame_id`, que já era desvinculada) apontando pra um agendamento específico. Ao apagar os agendamentos do médico (passos 4 e 6 da função), essas duas tabelas nunca eram desvinculadas primeiro, travando a exclusão sempre que o médico tivesse algum agendamento com mensagem de chat/WhatsApp associada.

**Correção** em `app/exclusao_usuario.py`:
- Import de `MensagemSuporte`, `Notificacao` e `ConversaWhatsapp` adicionado.
- Passo 1 ("Histórico puramente pessoal"): apaga `MensagemSuporte` e `Notificacao` do usuário (não dá pra só desvincular, coluna é obrigatória nos dois).
- Passos 4 e 6 (exclusão de agendamentos): antes de cada `db.session.delete(agendamento)`, agora desvincula `ChatMensagem.agendamento_id` e `ConversaWhatsapp.agendamento_id` dos agendamentos que vão ser apagados. Mantido o `db.session.delete()` por objeto (não um `.delete()` em massa) de propósito - o cascade que apaga o `ResultadoExame` junto é feito pelo ORM do SQLAlchemy (`cascade="all, delete-orphan"` na relação `Agendamento.resultado`), não por uma constraint `ON DELETE CASCADE` do próprio banco, então um `.delete()` em massa (que ignora o ORM) quebraria essa limpeza e geraria o mesmo tipo de erro só que na tabela `resultados_exame`.

Verificado com `python3 -c "import ast; ast.parse(...)"` (sintaxe OK) e releitura do arquivo do disco confirmando as linhas novas, incluindo a checagem específica de que o cascade do `ResultadoExame` continuou usando `db.session.delete()` por objeto.

**Terceira rodada (depois de testar de novo)**: o Silvan tentou excluir de novo e bateu num terceiro caso, dessa vez ao apagar os EXAMES (não mais os agendamentos): `ForeignKeyViolation` em `contagem_perguntas_dia_exame_id_fkey` - a tabela `contagem_perguntas_dia` (contador de perguntas/dia por paciente+exame, usado pro limite diário configurável) também referencia `exame_id` e nunca era limpa. Aproveitei pra revisar TODAS as tabelas que referenciam `exames.id` (`grep 'ForeignKey("exames.id")'` em `app/models.py`) em vez de esperar aparecer mais um caso, e encontrei um segundo problema pelo caminho, ainda não reportado como erro: a tabela de associação `exame_medicos_associados` (médicos extras vinculados a um exame, além do médico principal) só era limpa pelo lado do `medico_id` (passo 3, só os vínculos do próprio uid) - se outro médico também estivesse associado a um dos exames sendo apagados, aquela linha continuaria existindo e travaria a exclusão do exame da mesma forma, só que num teste futuro.

Corrigido: import de `ContagemPerguntasDia` adicionado; antes do `Exame.query.filter(...).delete()`, agora apaga as linhas de `ContagemPerguntasDia` desses exames (não dá pra só desvincular, `exame_id` é obrigatório ali) e remove qualquer linha de `exame_medicos_associados` pelo lado do `exame_id` (não só do `medico_id` como já era feito).

Aplicado só no `dev` (aguardando auto-commit do Silvan) - Silvan vai testar de novo após o deploy. Vale lembrar pra próxima vez que um novo modelo ganhar uma FK obrigatória pra `usuarios.id`, `agendamentos.id` OU `exames.id`: já checar se `exclusao_usuario.py` precisa saber dele - esse arquivo já causou 3 rodadas de erro 500 diferentes na mesma tentativa de exclusão, então vale considerar, numa próxima sessão, escrever um teste automatizado que crie um médico com pelo menos uma linha em CADA tabela que referencia `usuarios.id`/`agendamentos.id`/`exames.id` e confirme que a exclusão completa sem erro - mais confiável que ir descobrindo tabela por tabela via traceback de produção/dev.


## Bug corrigido: checkbox "exigir aprovação" do cadastro era ignorado (2026-09-29)

Silvan testou o cadastro público (`auth/cadastro`) desmarcando o checkbox "Exigir minha aprovação antes de responder o paciente" (ou seja, escolhendo que a IA responda direto, sem esperar aprovação) - mas depois de criar a conta, o painel mostrava a aprovação como EXIGIDA (toggle ligado), o oposto do que ele escolheu.

**Causa raiz**: a rota `cadastro()` em `app/routes_auth.py` nunca lia o campo `aprovacao_perguntas_paciente` do formulário - simplesmente não existia nenhuma linha `request.form.get("aprovacao_perguntas_paciente")` nessa função. Toda conta nova nascia com o valor padrão do próprio modelo (`Usuario.aprovacao_perguntas_paciente`, `default=True`), ignorando completamente a escolha feita na tela de cadastro.

**Correção**: adicionada a linha `usuario.aprovacao_perguntas_paciente = bool(request.form.get("aprovacao_perguntas_paciente"))` logo depois de setar `crm_numero`/`crm_uf`/`data_nascimento`. Funciona porque checkbox HTML desmarcado simplesmente não é enviado no POST - `bool(None)` vira `False` (não exigir aprovação), e `bool("1")` (valor do checkbox marcado, ver template) vira `True` (exigir aprovação) - coerente com o comportamento padrão de checkbox em formulário HTML.

Verificado com `python3 -c "import ast; ast.parse(...)"` (sintaxe OK) e releitura do arquivo confirmando a linha nova.

Aplicado só no `dev` (aguardando auto-commit do Silvan) - ele vai criar uma conta de teste nova depois do deploy pra confirmar que a escolha do checkbox agora é respeitada.


## Modelos de mensagem (templates do WhatsApp) recriados para o `media-dev` (2026-09-29)

Silvan perguntou se os modelos de mensagem (templates aprovados do WhatsApp, usados para mandar mensagem fora da janela de 24h - ver docstring de `app/whatsapp_envio.py`) são compartilhados entre dev e produção. Resposta: **não** - cada template pertence à conta do WhatsApp Business Account (WABA) onde foi criado/aprovado, e como o `media-dev` agora usa uma WABA própria ("Test WhatsApp Business Account", separada da "Silmaroli" de produção - ver seção "Novo app do WhatsApp para o ambiente dev" mais acima), os templates aprovados na produção não existem lá.

**Os 4 templates usados pelo sistema, conforme cadastrados na produção** (conferido no WhatsApp Manager, conta "Silmaroli", Gerenciador do WhatsApp > Modelos de mensagem):
- `resposta_a_paciente` (Utilidade, Portuguese BR, 2 variáveis: pergunta e resposta) - env var `WHATSAPP_META_TEMPLATE_RESPOSTA`.
- `agendamento_novo` (Utilidade, Portuguese BR, 3 variáveis) - env var `WHATSAPP_META_TEMPLATE_AGENDAMENTO_CRIADO`.
- `preparo_cadastrado_medico_msg` (Marketing, Portuguese BR, 1 variável) - env var `WHATSAPP_META_TEMPLATE_MEDICO_PREPARO_CADASTRADO`. Corpo: "Boa notícia, {{1}}! Seu modelo de preparo foi cadastrado com sucesso.\nAgora você já pode continuar os seus testes: cadastre um agendamento para o paciente de teste (criado com o seu nome) no menu "Agendar Exame"."
- `boas_vindas_clinica` (Marketing, Portuguese BR, 2 variáveis) - env var `WHATSAPP_META_TEMPLATE_BOAS_VINDAS`.

Os nomes de cada template precisam ser IDÊNTICOS aos já configurados nas variáveis de ambiente do `media-dev` no Render (ver seção "Task #6 concluída" mais acima) - por isso Silvan recriou os 4 na conta de teste usando exatamente os mesmos nomes, copiando o conteúdo (cabeçalho/corpo/variáveis) de cada um a partir da conta de produção. Os 4 foram enviados para análise da Meta e ficaram com status "Em análise" - depois de aprovados (normalmente rápido para templates simples de utilidade/marketing), o `media-dev` já poderá mandar mensagens de template normalmente, sem precisar alterar nada no Render (os nomes já batem).

**Pendência**: confirmar, depois de um tempo, se os 4 templates mudaram de "Em análise" para "Ativo"/aprovado na conta de teste - se algum for rejeitado, o motivo aparece na própria lista de modelos (coluna "Principal motivo do..."), e o texto pode precisar de ajuste (as políticas da Meta para templates variam por categoria - "Marketing" tem regras mais estritas que "Utilidade").


## Ajuste de comportamento: paciente de teste órfão agora é reaproveitado automaticamente (2026-09-29, pedido do Silvan)

Silvan cadastrou um novo médico no `dev` e reparou que o paciente de teste automático (ver `_paciente_teste_do_medico` em `app/routes_medico.py`) não foi criado - "Meus pacientes" veio vazio. Ao investigar pela tela "Novo paciente > Importar paciente pelo CPF", o próprio CPF do médico já existia na plataforma como um Paciente separado ("Silvan Oliveira", provavelmente sobra de um médico de teste excluído durante as correções desta sessão - excluir médico só desvincula o paciente que ele cadastrou, nunca apaga, ver `app/exclusao_usuario.py`).

Comportamento até então (decisão original do Silvan, 2026-09-10, documentada na própria função): SEMPRE que o CPF do médico já pertence a outro Paciente, a criação do paciente de teste é recusada (`PacienteMedicoConflitanteError`) e pulada em silêncio - de propósito, pra nunca arriscar sobrescrever/misturar dados de outra pessoa sozinho.

Silvan pediu: "ele deveria associar automático, mesmo nessa situação". Como isso reabre exatamente o risco que a proteção original evitava (se o conflito for com um paciente de OUTRA pessoa/clínica ainda ativa, associar sozinho misturaria dados de gente diferente), a implementação ficou mais específica em vez de remover a proteção:

- Nova função `_paciente_esta_orfao(paciente)`: True quando o Paciente conflitante não tem NENHUM dono - nem pessoal (`cadastrado_por_id` nulo) nem de clínica (nenhuma linha em `GrupoPaciente`).
- Na criação do paciente de teste: se o CPF conflitante pertence a um paciente ÓRFÃO, o registro é reaproveitado automaticamente (atualiza nome/data de nascimento/telefone e associa `cadastrado_por_id` ao médico atual) em vez de levantar a exceção - já manda a mensagem de boas-vindas normalmente, como se fosse criação nova.
- Na atualização do paciente de teste já existente (caso o médico mude o próprio CPF depois, em "Meus dados"): mesma lógica - se o conflito for órfão, o registro órfão é APAGADO (não reaproveitado, já que o médico já tem seu próprio paciente de teste; só limpa a duplicata) em vez de bloquear a atualização.
- Se o conflito NÃO for órfão (tem dono ativo - outro médico, outra clínica, ou paciente de verdade), o comportamento de sempre continua: recusa e cabe a quem chamou decidir manualmente.

Docstring de `_paciente_teste_do_medico` atualizada explicando a exceção. Verificado com `python3 -c "import ast; ast.parse(...)"` (sintaxe OK).

Aplicado só no `dev` (aguardando auto-commit do Silvan) - ele vai testar de novo criando outro médico (ou usando "Importar para esta clínica" manualmente pra resolver o caso já existente) após o deploy.


## Bug corrigido: link "Responder agora" do painel do médico ia para a tela errada (2026-09-29)

Reportado pelo Silvan com prints: no painel (`/equipe/`), o card "Perguntas
pendentes de resposta" tem um link "Responder agora" que deveria levar ao
"Portal de atendimento" (`/equipe/portal`, tela enxuta pensada como atalho
rápido no celular, sem menu/barra lateral), mas estava levando para a tela
completa de perguntas (`/equipe/perguntas`).

Causa: `app/templates/medico/dashboard.html` (linha do link) usava
`url_for('medico.perguntas_pendentes')` em vez de
`url_for('medico.portal_atendimento')`.

Corrigido trocando o `url_for` do link para `medico.portal_atendimento`.

## Ferramenta de teste de performance (2026-09-29, pedido do Silvan)

Pedido: gerar um número considerável de médicos e pacientes sintéticos no `media-dev`, para observar
como a aplicação responde com uma base de dados bem maior. Como este ambiente (sandbox de nuvem) não
tem `flask`/`psycopg2` nem acesso de rede para instalá-los, e o `device_bash` (máquina do Silvan) tem
Python mas sem acesso de rede para instalar pacotes nem ao Postgres direto, e o plano Free do Render
não tem Shell - não havia como rodar um script Python "avulso" (`python script.py`) diretamente contra
o banco do dev. Solução: em vez de um script avulso, virou uma ferramenta dentro da própria aplicação
(reaproveita a conexão com o banco que o Render já mantém).

**Novo módulo `app/performance_teste.py`**: gera (`gerar_medicos_teste`/`gerar_pacientes_teste`) e apaga
(`apagar_dados_teste`) médicos/pacientes sintéticos via `bulk_insert_mappings` (rápido, sem passar pelas
rotas normais de cadastro nem pelas cascatas do ORM). Cada médico é solo (sem Grupo), com todas as
permissões administrativas e licença em trial; cada paciente tem `cadastrado_por_id` apontando pra um
desses médicos, em rodízio. Todos claramente identificáveis (e-mail com prefixo `medico.perfteste`, nome
de paciente com prefixo `Paciente PerfTeste`) e usam faixas de CPF/telefone bem distintas das reais
(`99.000.000.000+` para médico, `88.000.000.000+` para paciente), para nunca colidir com dado de verdade
nem ser confundido com ele.

**Novas rotas em `app/routes_dono.py`** (só o dono acessa, senha de confirmação obrigatória em toda
ação, mesmo padrão de `dono.limpar_dados`):
- `GET /dono/ferramentas/performance` - mostra quantos médicos/pacientes de teste já existem e os
  formulários de gerar/apagar (`app/templates/dono/ferramentas_performance.html`).
- `POST /dono/ferramentas/performance/gerar` - gera até 2.000 médicos e/ou 10.000 pacientes por clique
  (limite de segurança, pra não travar a requisição/worker do Render gerando um volume enorme de uma vez
  só - para um lote maior, é só clicar de novo).
- `POST /dono/ferramentas/performance/limpar` - apaga TODOS os médicos/pacientes de teste (só eles,
  identificados pelo mesmo prefixo).

**Atualização (2026-09-29, mesmo dia)**: a pedido do Silvan, ganhou um link de verdade no menu do
painel do dono ("Ferramentas", ao lado de "Meus dados") - deixou de ser só acessível digitando a URL
direto. Continua exigindo a senha do dono em toda ação (gerar/apagar), então o link em si não é um
risco extra.

**Pendência/recomendação**: esta ferramenta não deveria ser promovida para `main`/produção - se algum
dia isso for cogitado, vale ou removê-la antes, ou adicionar uma proteção extra (ex.: só funcionar
quando uma variável de ambiente `AMBIENTE=dev` estiver definida) para não correr o risco de alguém
gerar dados sintéticos em produção por engano.

## Bug reportado + toggle novo: checagem de dicionário rejeitando perguntas legítimas (2026-09-29)

Reportado pelo Silvan com prints do WhatsApp: perguntas normais do paciente ("Paracetamol e dipirona
estão liberados?", "Se eu tiver dor ou febre durante o preparo, qual medicamento posso usar?") estavam
sendo recusadas com "Não consegui entender essa mensagem".

**Causa**: `_eh_mensagem_com_muitas_palavras_desconhecidas` (`app/whatsapp_conversa.py`, pedido do
Silvan de 2026-09-24) passou a valer de verdade depois que o `pyspellchecker` foi instalado no deploy
mais recente (antes disso era um no-op silencioso). Essa checagem marca a mensagem como "sem sentido"
quando 2+ palavras (3+ letras) não estão no dicionário genérico de português do pacote - que não conhece
nome de medicamento ("paracetamol", "dipirona") nem, aparentemente, algumas conjugações menos comuns
("tiver"). Resultado: justamente perguntas sobre medicamento (o tipo mais comum nesse contexto) caem
nesse filtro.

**Pedido do Silvan**: em vez de resolver isso "escondido" no código, colocar um parâmetro em
Configurações (área do dono) para ligar/desligar essa checagem por dicionário à vontade.

**Implementado**:
- `PlataformaConfig.verificar_dicionario_chat` (novo campo booleano, `app/models.py`) - nasce `True`
  (mesmo comportamento que já estava valendo). Migração correspondente em `migrar_banco.py`
  (`ALTER TABLE plataforma_config ADD COLUMN IF NOT EXISTS verificar_dicionario_chat BOOLEAN NOT NULL
  DEFAULT TRUE;`).
- `app/whatsapp_conversa.py`: `_eh_mensagem_com_muitas_palavras_desconhecidas` agora devolve `False` sem
  fazer nada quando `PlataformaConfig.obter().verificar_dicionario_chat` é `False`.
- Nova rota `POST /dono/configuracoes/dicionario-chat` (`app/routes_dono.py`) e um novo card em
  Configurações (`app/templates/dono/dashboard.html`, aba "Configurações") com um switch "Rejeitar
  mensagens com palavras desconhecidas pelo dicionário".

**Pendência**: essa checagem por si só continua sem saber diferenciar "paciente mandando lixo" de
"paciente perguntando sobre remédio" - se o Silvan preferir manter a checagem ligada só que mais
inteligente (em vez de simplesmente desligá-la), uma opção futura é não contar como "desconhecida" uma
palavra que bate com o nome de algum `Medicamento` já cadastrado, antes de consultar o dicionário.

## Painel do dono: resumo de "Grupos" na Visão geral virou resumo de licença por médico (2026-09-29)

Depois de gerar os médicos de teste de performance, o Silvan notou que os indicadores de "Grupos na
plataforma" (Total/Ativos/Em trial/Inadimplentes-Bloqueados) na aba "Visão geral" não reagiam ao volume
novo de médicos - o que é esperado: esses 4 números sempre contaram `Grupo.status` (clínicas), nunca
médico. Ao explicar isso, o Silvan apontou o ponto de fundo: **a licença sempre é por médico (Fatia 8),
nunca por clínica/Grupo** - então esse resumo baseado em Grupo nunca refletiu de verdade "quem está
pagando/trial/inadimplente" nesta plataforma, com ou sem dado de teste.

**Mudança**: os mesmos 4 cards (pedido explícito do Silvan: "usar os cards que já existem hoje", sem
criar cards novos) passaram a contar `Usuario.licenca_status` dos médicos, em vez de `Grupo.status`:
- `app/routes_dono.py` (rota `dono.dashboard`): novo `resumo_licencas`, contado direto no banco via
  `GROUP BY` (`func.count`), sem carregar cada `Usuario` em Python - importante com potencialmente
  milhares de médicos (ver a ferramenta de teste de performance, seção acima). De propósito, NÃO chama
  `Usuario.verificar_vencimento_licenca()` aqui (isso já roda a cada acesso autenticado do próprio
  médico, via `staff_required`) - repetir para cada médico só para exibir o dashboard do dono seria uma
  consulta extra por médico, desnecessária aqui.
- `app/templates/dono/dashboard.html`: o card antes chamado "Grupos na plataforma" (na aba Visão geral)
  virou "Licenças de médico" ("Total de médicos"/"Ativos"/"Em trial"/"Inadimplentes / Bloqueados").

**O que NÃO mudou**: a aba "Grupos" (lista completa de clínicas, com membros/médicos/status/vencimento
de cada uma) continua exatamente como estava - ela é sobre Grupo mesmo, faz sentido continuar existindo
separada. O card "Grupos de trabalho criados" no topo da Visão geral também não mudou.

## Bug corrigido: resposta da IA recomendando "confirme com seu médico" (2026-09-29)

Reportado pelo Silvan com print da tela de aprovação ("Rascunho final"): a resposta sugerida pela IA
para "Paracetamol e dipirona estão liberados?" terminava com "...seria importante confirmar com seu
médico antes de tomar, especialmente se você já usa outros medicamentos." - texto sem sentido neste
produto: esta MESMA pergunta já está passando pela revisão do médico (fila de aprovação) antes de
chegar ao paciente, então "confirme com seu médico" é redundante/confuso. Pedido do Silvan: essa frase
(ou parecida) nunca deve sobrar no rascunho enviado ao paciente, em nenhum merge/síntese de resposta.

**Implementado em `app/ia_preparo.py`**:
- Nova função `_remover_recomendacao_de_consultar_medico(texto)`: remove, por regex, qualquer FRASE
  inteira (delimitada por ponto/exclamação/interrogação) que mencione "médico(a)" junto com um verbo de
  "buscar confirmação" (confirmar/consultar/conversar/falar/perguntar/verificar/checar). Remove a frase
  toda (não só o trecho específico) para nunca devolver algo gramaticalmente quebrado - se a frase
  também trazia informação útil, prefere perder essa informação a manter a recomendação sem sentido.
  Não afeta menção a "secretaria/equipe" (escalar pra equipe ainda faz sentido em alguns casos, ver
  NAO_SEI_ENCAMINHAR). Se a remoção zerasse a resposta por completo, devolve o texto original sem
  alterar nada (mais seguro que mandar uma resposta vazia).
- Aplicada num ÚNICO ponto dentro de `responder_com_ia`, logo depois que `final` é decidido - cobre os
  4 caminhos que podem preenchê-lo (síntese de duas respostas divergentes, as duas coladas lado a lado
  quando não dá pra sintetizar, concordância entre as duas, ou resposta de uma IA só).
- Reforço no próprio `PROMPT_SISTEMA`: nova regra proibindo explicitamente a IA de recomendar "confirme/
  consulte/converse/fale com o médico" em qualquer resposta - mas o filtro por código acima é o que
  garante isso de fato (a instrução no prompt já existia de forma mais restrita para o caso
  MEDICAMENTO_NAO_CADASTRADO_REVISAR e mesmo assim vazou nesse caso reportado - depender só da IA seguir
  a instrução não é confiável o bastante).

Testado manualmente (fora da suite automatizada) com os 3 textos exatos dos prints do Silvan - nos 3
casos a frase problemática foi removida corretamente, sem quebrar o restante da resposta.

## Bug corrigido: 502 Bad Gateway em "Gerar cobranças do ano para todos" (2026-09-29)

Reportado pelo Silvan com print (502 Bad Gateway do Render) ao clicar em "Gerar cobranças do ano para
todos" (`dono.licencas_gerar_cobrancas_ano`), depois de gerar os 1000 médicos de teste de performance
(ver seção acima, `app/performance_teste.py`).

**Causa**: a rota SEMPRE incluiu todo médico em ciclo mensal, mesmo os ainda em TRIAL (que não deveriam
ser cobrados ainda de qualquer forma - isso já era um problema de comportamento, não só de
performance). Para cada médico elegível e cada mês restante do ano (até ~3 neste caso: out/nov/dez), a
rota faz até 2 chamadas de rede REAIS ao Mercado Pago (link de pagamento + Pix) - tudo síncrono, dentro
de uma única requisição HTTP. Com 1000 médicos de teste (todos em trial, então antes deste fix TODOS
entravam), isso significava até ~6000 chamadas de rede numa única requisição - o worker do Render
travava e acabava sendo encerrado bem antes de terminar, resultando no 502.

**Corrigido em `app/routes_dono.py`**:
- Filtro agora exige `licenca_status in ("ativa", "inadimplente")` - médico em trial nunca entra nesta
  rota (correção de comportamento: ele ainda não está sendo cobrado, gerar cobrança de licença pra quem
  está no período gratuito não fazia sentido, com ou sem dado de teste).
- Processa no máximo `LIMITE_MEDICOS_POR_CLIQUE_COBRANCA_ANO = 100` médicos por clique (mesmo padrão já
  usado na ferramenta de teste de performance) - se sobrar mais gente elegível, a mensagem de resumo
  avisa e basta clicar de novo. Isso é uma rede de segurança pensada para o crescimento real da base, não
  só para o cenário de teste.
- Texto de ajuda em `app/templates/dono/usuarios.html` atualizado para refletir os dois critérios novos.

**Nota**: os 1000 médicos de teste de performance nascem em trial (ver `app/performance_teste.py`) -
antes do fix, a rota incluía TODO médico em ciclo mensal, trial ou não, então os 1000 entravam de
qualquer jeito, e foi exatamente isso que causou o 502. Depois do fix, esse mesmo lote de teste nem
chegaria a entrar na rota (todos em trial) - mas o limite de 100 por clique continua valendo pra
proteger contra o cenário real de a base crescer o suficiente para ter, ela mesma, mais de 100 médicos
elegíveis (ativa/inadimplente) de uma vez.

## Botão "Gerar link de pagamento" em "Minha licença" do médico (2026-09-29, pedido do Silvan)

Antes, o link "Pagar agora" (Checkout Pro) de um mês só existia se o dono tivesse gerado em `/dono/usuarios` (`dono.usuario_licenca_pagamento_cobrar`, que continua igual). Agora o próprio médico gera, mês a mês, no calendário de "Minha licença" - decisão do Silvan: botão POR MÊS EM ABERTO (não um botão único de "todos os meses"), ao lado do "Gerar Pix" que já existia.

- **`app/routes_medico.py`**: nova rota `medico.minha_licenca_gerar_link` (POST `/equipe/minha-licenca/pagamentos/<id>/link`), mesmo padrão de `minha_licenca_gerar_pix`: só médico, 404 se o pagamento é de outro médico, recusa mês já pago, trata `MercadoPagoNaoConfigurado`/`ValueError` (sem valor definido)/erro genérico com mensagem clara. Import de `criar_preferencia_pagamento` adicionado.
- **Ciclo mensal**: chama `criar_preferencia_pagamento(pagamento)` (`external_reference` = `licenca_pagamento:<id>`, o mesmo formato que o webhook já entende - nenhuma mudança no webhook).
- **Ciclo anual**: só o mês vigente (mês-âncora) pode gerar, e a cobrança é a anual (`criar_preferencia_pagamento_anual`, `licenca_anual:<id>`); mês futuro é recusado pra não duplicar cobrança.
- **`app/templates/medico/minha_licenca.html`**: novo macro `link_bloco(p)`. O botão só aparece enquanto o mês não tem `mp_init_point`; depois vira "Pagar agora". Também aparece no card de "Pagamento anual pendente" quando ainda não há link.
- **Teste**: `test_licenca_gerar_link_medico.py` (novo, mock de `requests.post`, sem rede) - botão visível, sem credenciais, geração com credenciais + "Pagar agora", sem valor definido, isolamento entre médicos, mês pago, ciclo anual.
- **Verificação feita**: sintaxe Python dos arquivos e renderização Jinja do template (3 cenários) conferidas. **A suíte NÃO foi executada** nesta sessão (sem Flask/PyPI acessível no ambiente) - rodar `DATABASE_URL=sqlite:///teste_licenca_gerar_link.db python test_licenca_gerar_link_medico.py` e também `test_pix_licenca.py`/`test_licenca_pagamento_valor_e_gateway.py` (regressão) antes de promover pro `main`.

## Botão "Aplicar valor padrão a todos" em /dono/usuarios (2026-09-29, pedido do Silvan)

Problema reportado com prints: o Silvan definiu o valor mensal padrão (R$ 150,00, Configurações > Licença de médico), mas o médico continuou com "Valor mensal: ainda não definido" e o "Gerar link de pagamento" (ver seção anterior) recusava com "Ainda não há um valor de licença definido para a sua conta". Causa: o padrão só é copiado pro médico NO CADASTRO (`routes_auth.cadastro`) - médico que já existia (ou se cadastrou com o padrão em branco) fica sem valor pra sempre, e o mês dele também nasce sem valor (`garantir_meses_licenca` tira a "fotografia" do valor do médico).

- **`app/routes_dono.py`**: nova rota `dono.licencas_aplicar_valor_padrao` (POST `/dono/usuarios/aplicar-valor-padrao`). Regras decididas com o Silvan: (1) só médico SEM valor (None) recebe o padrão - valor individual negociado nunca é sobrescrito (vale pro mensal e pro anual); (2) meses em aberto (ciclo mensal, não pago, sem link/Pix, sem valor) também recebem o valor; mês pago ou com cobrança já gerada não muda. Sem chamada de rede. Se não houver padrão configurado, só avisa. Mostra resumo (quantos médicos/meses atualizados).
- **`app/templates/dono/usuarios.html`**: botão "Aplicar valor padrão a todos" (com confirmação) ao lado de "Gerar itens do ano para todos".
- **Teste**: `test_licencas_aplicar_valor_padrao.py` (novo) - sem padrão, aplicar sem sobrescrever valor próprio, mês em aberto vs. pago/com link, ciclo anual, idempotência, acesso só do dono. **Ainda NÃO executado** (sem Flask/PyPI no ambiente do assistente) - rodar no terminal do Silvan.

## "Terceira IA": base de conhecimento compartilhada - ESPECIFICAÇÃO E FATIA 1 (2026-09-29, pedido do Silvan)

**Ideia**: hoje o paciente pergunta e duas IAs respondem (Claude/ChatGPT/Gemini, o dono escolhe o par, e a Claude arbitra divergência). Vamos adicionar uma TERCEIRA voz: uma base de conhecimento própria do app (perguntas e respostas de preparo por tipo de exame), consultada por busca de similaridade. Não é um modelo treinado, é uma base com busca.

### Decisões do Silvan (definem as próximas fatias - não reabrir sem ele)
1. **A base é do app (global, todas as clínicas)** e se alimenta sozinha das perguntas respondidas pelos médicos.
2. **O preparo cadastrado pelo médico é SEMPRE o prioritário.** A base só complementa.
3. **Aprovação do médico só quando a resposta da base for "muito diferente" das IAs.** Quem julga "muito diferente" é o ÁRBITRO CLAUDE (reaproveitar `_respostas_divergem` em `app/ia_preparo.py`), não similaridade de texto. Isso vale para as duas comparações: base x IAs e edição do médico x base.
4. **Ao comparar, diferenças só de prazo/horas NÃO contam como divergência** (jejum de 6h vs 8h varia por clínica).
5. **Se o médico editar a resposta e ela ficar muito diferente da base, a base é ATUALIZADA** (guardar histórico da versão anterior, para desfazer).
6. **Interruptor na área do dono** para usar ou não a terceira IA (desligada = tudo como hoje). Também na área do dono: **configuração de qual provedor faz a busca** (OpenAI/Gemini embeddings, ou palavra-chave).
7. **Ao carregar o preparo, o médico informa o TIPO DE EXAME** (dropdown de lista criada por nós) - FEITO na fatia 1.
8. **Médico excluído: as respostas dele na base NÃO são apagadas** (guardar nome da autoria como texto e soltar o vínculo; ajustar `app/exclusao_usuario.py`, que já teve erro 500 por FK).
9. **Por especialidade, o médico pode ver a base e SUGERIR alterações, aprovadas pelo dono.** Exige campo novo "especialidade" no cadastro do médico (dropdown) - não existe hoje.
10. **Sem Excel**: a carga inicial é inserção direta na base (migração/script), não planilha.
11. Recomendações minhas aceitas: **generalizar o texto antes de salvar na base** (remover nome de paciente, telefone, dados da clínica e detalhes de protocolo - LGPD) e mostrar a base como uma 4ª coluna "Base" na tela de aprovação do médico, com a fonte visível.

### Ordem das fatias
1. **[FEITA, ver abaixo]** Tipos de exame + campo no preparo + tela do dono.
2. **[FEITA, ver abaixo]** Base de conhecimento (tabela + tela do dono + interruptor + provedor de busca).
3. **[FEITA, ver abaixo]** Integração na resposta (4ª coluna, árbitro, aprovação só quando divergir).
4. Auto-alimentação e atualização por edição do médico (com generalização e prazo ignorado).
5. Especialidade do médico + sugestões de alteração aprovadas pelo dono.

### Fatia 1 - Tipos de exame (implementada)
- **`app/models.py`**: novo modelo `TipoExame` (`tipos_exame`: nome único, `especialidades` em texto separado por vírgula, `ativo`, `ordem`). `PreparoModelo.tipo_exame_id` (FK, nullable) + relação `tipo_exame`. O tipo fica no PREPARO (`PreparoModelo`), que é o que o médico "carrega".
- **`app/tipos_exame_padrao.py`** (novo): lista inicial com 66 tipos de exame que exigem preparo (endoscopia/digestivo, ultrassom, tomografia/ressonância, radiografias contrastadas, medicina nuclear, cardiologia, laboratório, ginecologia/urologia, pneumologia/neurologia, oftalmo/otorrino), cada um ligado a especialidades. `semear_tipos_exame()` só INSERE o que falta, nunca altera nem reativa o que o dono mexeu.
- **`migrar_banco.py`**: semeia a lista logo após o `db.create_all()` e adiciona `ALTER TABLE preparo_modelos ADD COLUMN IF NOT EXISTS tipo_exame_id`.
- **`app/routes_medico.py`**: `_tipos_exame_ativos()` e `_ler_tipo_exame()`. Novo preparo: tipo OBRIGATÓRIO (só quando existem tipos ativos, então o banco de testes vazio não trava). Editar: preparo antigo sem tipo não é obrigado a escolher, e um tipo que o preparo já tinha continua válido mesmo se o dono o inativou depois.
- **`app/templates/medico/preparo_modelo_form.html`**: dropdown "Tipo de exame".
- **Área do dono**: nova aba "Tipos de exame" (`/dono/tipos-exame`): adicionar, renomear/ajustar especialidades, ativar/inativar, com contagem de preparos por tipo e aviso de preparos sem tipo. Rotas `dono.tipos_exame*` em `app/routes_dono.py`, template `dono/tipos_exame.html`, item no `_menu.html`.
- **Teste**: `test_tipos_exame.py` (novo). **NÃO executado** nesta sessão (sem Flask no ambiente do assistente): conferidos só a sintaxe Python e a renderização Jinja. Rodar no terminal: `DATABASE_URL=sqlite:///teste_tipos_exame.db python test_tipos_exame.py` e, de regressão, `test_preparo_form_abas_importar.py` e `test_dono_conteudo_clinico.py` (criam preparos pelo formulário).
- **Pendência do Silvan**: revisar a lista inicial de 66 tipos (aba "Tipos de exame" depois do deploy) e ajustar o que quiser. Preparos já cadastrados ficam "sem tipo" até o médico escolher ao editar.

### Fatia 2 - Base de conhecimento, interruptor e provedor de busca (implementada, 2026-09-29)
- **`app/models.py`**: `BaseConhecimentoItem` (`base_conhecimento`: tipo de exame, pergunta, resposta, fonte, `origem` internet/medico/dono, `status` ativo/inativo, `revisado`, autoria `autor_usuario_id` (FK `ON DELETE SET NULL`) + `autor_nome` como texto, `embedding` JSON + `embedding_modelo`, `vezes_utilizada`) e `BaseConhecimentoHistorico` (versão anterior a cada mudança de texto, permite desfazer). `PlataformaConfig.base_conhecimento_ativa` (interruptor, padrão DESLIGADO) e `base_busca_provedor` (`palavra_chave`/`openai`/`gemini`, padrão `palavra_chave`).
- **`app/base_conhecimento.py`** (novo): `gerar_embedding` (OpenAI `text-embedding-3-small` ou Gemini `gemini-embedding-001`, modelos trocáveis por env `OPENAI_EMBEDDING_MODEL`/`GEMINI_EMBEDDING_MODEL`, nunca levanta exceção), `atualizar_embedding_do_item`, `buscar_na_base(pergunta, tipo_exame_id, limite)`: só itens ATIVOS do tipo dado, em modo embeddings só compara vetores do MESMO modelo e cai para palavra-chave se a API falhar. Reaproveita `palavras_chave` do `faq_engine`. Limiares iniciais `LIMIAR_PALAVRA_CHAVE=0.6` e `LIMIAR_EMBEDDING=0.70` são CHUTES a calibrar com a tela "Testar busca". Simulação offline: palavra-chave acerta perguntas com vocabulário parecido ("posso dirigir depois" -> 1.00) mas falha em paráfrases ("remédio para limpar o intestino não funcionou" -> 0.20), que é o motivo de existir o modo embeddings.
- **`app/base_conhecimento_padrao.py`** (novo): carga inicial de 15 perguntas de COLONOSCOPIA, reescritas com palavras próprias, com fonte, SEM prazos/horas/doses e sem "confirme com seu médico". Entram como `origem=internet`, `revisado=False`. Só insere o que falta, nunca altera item que o dono editou. Chamada no `migrar_banco.py` logo após semear os tipos de exame. **Só colonoscopia por enquanto** - os demais tipos precisam de pesquisa própria e revisão.
- **`migrar_banco.py`**: `ALTER TABLE plataforma_config` para as 2 colunas novas + semeadura da base.
- **`app/exclusao_usuario.py`**: ao excluir um médico, os itens dele na base NÃO são apagados, só perdem o vínculo (`autor_usuario_id` = NULL), o nome fica em `autor_nome`.
- **Área do dono** (nova aba "Base de conhecimento", `/dono/base-conhecimento`, rotas `dono.base_conhecimento*`, template `dono/base_conhecimento.html`): interruptor + provedor de busca, adicionar/editar (guarda histórico, marca revisado)/inativar/desfazer/marcar revisado, filtros, aviso de itens não revisados, "Calcular vetores de busca" (limite de 40 por clique, cada item é uma chamada de rede: mesma lição do 502) e "Testar busca" para calibrar antes de ligar.
- **Ainda NÃO integrado ao chat**: com a base ligada ou desligada, o comportamento do paciente/médico é idêntico ao de antes. A integração é a fatia 3.
- **Não verificado**: as chamadas reais às APIs de embeddings (OpenAI/Gemini) não foram testadas contra a API de verdade, só simuladas. O custo dos embeddings NÃO é registrado em `ChamadaIA` (avaliar na fatia 3).
- **Teste**: `test_base_conhecimento.py` (novo, provedor de embeddings simulado, sem rede). **NÃO executado** (sem Flask no ambiente do assistente): conferidos só a sintaxe e a renderização Jinja. Rodar: `DATABASE_URL=sqlite:///teste_base_conhecimento.db python test_base_conhecimento.py`, mais `test_tipos_exame.py`.

### Fatia 3 - Integração da base na resposta do chat (implementada, 2026-09-29)
Comportamento (decisões do Silvan): com o interruptor LIGADO (aba "Base de conhecimento") a base é consultada em toda pergunta que passou pelas IAs. **O preparo cadastrado continua sendo o prioritário**: a base NUNCA substitui a resposta das IAs (que se baseiam no preparo), só complementa.
- **IAs responderam**: o árbitro Claude compara a resposta delas com a da base **ignorando diferenças só de prazo/horas/dose** (`_respostas_divergem(..., ignorar_prazos=True)`). Se são "muito diferentes" -> `exige_revisao_base=True`: o médico revisa MESMO com a aprovação geral desligada (mesmo mecanismo de `exige_revisao_medicamento`). Se não divergem, a base só aparece como 3ª voz, sem revisão extra. Sem árbitro disponível (sem ANTHROPIC_API_KEY) conta como divergente (mais seguro). O rascunho final continua sendo o das IAs.
- **IAs sem resposta** (preparo não cobre, erro, sem chave) e a base achou algo: o rascunho passa a ser a resposta da base, SEMPRE com revisão do médico.
- **A base não entra** quando: está desligada, o preparo do exame não tem tipo de exame (`PreparoModelo.tipo_exame_id`), nada parecido foi achado, ou a IA julgou a mensagem sem sentido. Uma falha na base é logada e o chat segue só com as IAs.
- **`app/ia_preparo.py`**: a função antiga virou `_responder_com_duas_ias` (intacta) e `responder_com_ia` agora é um wrapper que chama `_aplicar_base_de_conhecimento`. Retorno ganhou `por_provedor["Base"]`, `base` (item_id, score, método, divergiu, preencheu_lacuna) e `exige_revisao_base`. A resposta da base passa pelo mesmo filtro que remove "confirme com seu médico". Cada uso conta em `BaseConhecimentoItem.vezes_utilizada`.
- **`PerguntaPendente`**: colunas novas `resposta_bruta_base`, `base_item_id` (FK, ON DELETE SET NULL) e `base_divergiu`; `migrar_banco.py` com os 3 `ALTER TABLE`. Gravadas nos 3 pontos que criam a pergunta: `routes_paciente.chat`, `whatsapp_conversa._responder_pergunta` e o chat de teste do médico em `routes_medico`. As duas primeiras também passaram a exigir revisão quando `exige_revisao_base`.
- **`medico/perguntas.html`**: 4ª coluna "Base de conhecimento" (com a fonte e link), badge "Base diverge" no cabeçalho e um alerta explicando se a base divergiu das IAs ou se o rascunho veio só da base.
- **Verificação feita**: sintaxe dos arquivos, renderização Jinja da tela nos 3 cenários (só IA, IA + base divergente, só base) e a lógica de `responder_com_ia` EXECUTADA com peças simuladas (não diverge, diverge, lacuna, sem tipo, desligada, sem sentido, falha na base, prompt do árbitro com/sem `ignorar_prazos`) - tudo como esperado.
- **Teste**: `test_base_integracao_chat.py` (novo, IAs e árbitro simulados). **NÃO executado** com Flask/banco (sem Flask no ambiente do assistente). Precisa de banco recriado + seed: `DATABASE_URL=sqlite:///teste_base_integracao.db python seed.py` e depois o teste. Rodar também os testes de regressão do chat/perguntas (`test_whatsapp_pergunta.py`, `test_perguntas_medico_so_do_proprio_exame.py`).
- **Limitação conhecida**: preparos cadastrados antes desta mudança não têm tipo de exame, então a base não os atende até o médico escolher o tipo ao editar o preparo.
- **Custo**: a chamada extra do árbitro (base x IAs) é registrada como as demais em `ChamadaIA`. Embeddings ainda não.

### Fatia 4 - A base aprende com as respostas dos médicos (implementada, 2026-09-29)
- **Interruptor próprio** na aba "Base de conhecimento" do dono: "Aprender com as respostas dos médicos" (`PlataformaConfig.base_aprendizado_ativo`, padrão DESLIGADO, `ALTER TABLE` em `migrar_banco.py`). Independente do interruptor que liga o USO da base.
- **Gancho**: `medico.perguntas_responder` chama `app.base_aprendizado.agendar_aprendizado(...)` depois de gravar a resposta. Só para respostas de MÉDICO (secretaria não alimenta a base) e só quando há o que aprender: resposta manual a pergunta "pendente", ou rascunho da IA/base revisado pelo médico. Rascunho automático do preparo cadastrado (sem IA) não entra. Roda em thread em segundo plano (não atrasa a resposta ao paciente); falha só vai para o log. Em teste, `app.config["BASE_APRENDIZADO_SINCRONO"]=True` roda na hora.
- **Generalização (LGPD)**: a Claude reescreve pergunta e resposta de forma genérica (sem nomes, telefones, valores; prazos/horas/doses viram "no prazo indicado no seu preparo") e descarta o que não é dúvida geral de preparo (agendamento, resultado, preço etc.). Depois um regex (`contem_dado_pessoal`) barra telefone, CPF, e-mail, link e R$ que tenham sobrado. Custo registrado em `ChamadaIA` (`base_conhecimento_aprendizado`).
- **Regras**: exige tipo de exame no preparo. Sem item parecido (similaridade >= `LIMIAR_ATUALIZACAO`=0.85, chute a calibrar) -> CRIA item (origem "medico", não revisado, autor = médico). Item parecido + médico EDITOU (ou respondeu à mão) + árbitro Claude diz "muito diferente" ignorando prazos -> ATUALIZA, guarda a versão anterior em `BaseConhecimentoHistorico` (dono pode desfazer) e volta a "não revisado". Aprovar o rascunho sem editar nunca sobrescreve item existente.
- **Excluir médico**: os itens ficam (autoria vira só texto, fatia 2).
- **Teste**: `test_base_aprendizado.py` (generalização e árbitro simulados). **NÃO executado** (sem Flask no ambiente do assistente): só sintaxe conferida. Precisa de seed: `DATABASE_URL=sqlite:///teste_base_aprendizado.db python seed.py` e depois o teste. Rodar também a regressão `test_perguntas_medico_so_do_proprio_exame.py` e `test_whatsapp_pergunta.py`.
- **Não verificado**: a chamada real à Claude para generalizar (formato JSON, qualidade do texto). Ligar em dev e conferir os itens criados na tela do dono antes de ligar em prod.

### Fatia 5 - Especialidade, base por especialidade e sugestões dos médicos (implementada, 2026-09-29)
- **Especialidade**: `Usuario.especialidade` (String 80, `ALTER TABLE` em `migrar_banco.py`). Dropdown em `app/especialidades.py` (nomes iguais aos de `tipos_exame_padrao.py`), no cadastro (só médico) e em "Meus dados". OPCIONAL de propósito (não quebra cadastros/testes antigos); valor fora da lista é ignorado. Lista via `app_context_processor` de `routes_auth`.
- **Tela do médico** "Base compartilhada" (`medico.base_compartilhada`, menu lateral só para médico): somente leitura, itens ATIVOS dos tipos de exame cuja lista de especialidades contém a dele (sem diferenciar maiúsculas) OU que não têm especialidade definida. Sem especialidade no cadastro: aviso com link para Meus dados.
- **Sugestões** (`BaseConhecimentoSugestao`, tabela nova via `create_all`): médico sugere alteração de um item ou item novo (só em tipos da sua especialidade); reenviar para o mesmo item substitui a pendente. A base NÃO muda até o dono aprovar.
- **Dono**: `dono.base_sugestoes` (fila, link/contador na aba Base de conhecimento). Aprovar (pode ajustar o texto): alteração -> versão anterior no histórico, item vira revisado, embedding recalculado; item novo -> entra ativo, revisado, origem "medico", autor = médico. Rejeitar com recado opcional. O médico recebe `Notificacao` (tipo `sugestao_base`) nas duas decisões.
- **Excluir médico**: itens e sugestões ficam (autoria vira só texto).
- **Teste**: `test_base_sugestoes.py` (banco recriado, sem seed). **NÃO executado** (sem Flask no ambiente do assistente): só sintaxe e parse Jinja. Rodar também regressão de cadastro/Meus dados (`test_*cadastro*`, `test_meus_dados*` se existirem).
- **Fica para depois**: sugestão de EXCLUSÃO/inativação de item pelo médico; conteúdo de outros exames além de colonoscopia.

### Carga 2 da base - Endoscopia digestiva alta (2026-09-29)
- `app/base_conhecimento_padrao.py` ganhou 13 itens de "Endoscopia digestiva alta" (jejum, água, remédios, diabetes, anticoagulante, acompanhante, dirigir, alimentação depois, chiclete/cigarro, dentadura, sintomas normais, sinais de alerta), reescritos com palavras próprias a partir de Instituto Victor Dib, Sedig e Nav (Dasa), com a fonte em cada item. Sem prazos/horas/doses e sem "confirme com o médico" (o teste confere). Entram como origem "internet", não revisados; a carga é insert-only (roda no `migrar_banco.py` no próximo deploy).
- **Cuidado editorial**: as fontes divergem em prazos (jejum, tempo sem dirigir), por isso os itens mandam seguir o preparo cadastrado em vez de citar números.
- `test_base_conhecimento.py` ajustado: a checagem "respeita o tipo de exame" e a do item inativo deixaram de assumir que endoscopia não tem itens parecidos. Continua **NÃO executado** (sem Flask no ambiente do assistente).
- Próximos tipos sugeridos por volume de dúvida: ressonância magnética, tomografia com contraste, ultrassonografia abdominal, exames de sangue (jejum).

### Carga 3 da base - Ressonância, tomografia, ultrassom de abdome e exames de sangue (2026-09-29)
- `app/base_conhecimento_padrao.py` ganhou 20 itens (agora 48 no total): 6 de "Ressonância magnética com contraste" (jejum, marcapasso/implante, roupa e joias, claustrofobia, barulho/imobilidade, gravidez), 6 de "Tomografia computadorizada com contraste" (jejum, alergia, rins, metformina, sensação do contraste, cuidados depois), 3 de "Ultrassonografia de abdome total" (jejum, água/bexiga cheia, dieta contra gases) e 5 de "Exames de sangue com jejum..." (água, café/chiclete, remédios, exercício, comeu sem querer). Fontes: Doctoralia, Mais Laudo, Instituto da Imagem, Diagnósticos do Brasil. Reescritos, sem prazos/horas/doses. Origem "internet", não revisados, insert-only.
- **Vale o dono revisar**: as fontes citam prazos de jejum diferentes (ex.: 4 a 6 vs 8 a 12), por isso nenhum número entrou nos textos - todos mandam seguir o preparo cadastrado.
- **Lacuna**: cada tipo cobre só o essencial. Ressonância e tomografia SEM contraste, ultrassom pélvico/transvaginal (bexiga cheia), curva glicêmica, ecocardiograma e outros tipos da lista ainda não têm itens. Como a base também aprende com as respostas dos médicos (fatia 4), os itens tendem a crescer sozinhos onde há mais perguntas.
- Sem execução de teste (sem Flask no ambiente do assistente): conferidos sintaxe, nomes de tipo existentes em `tipos_exame_padrao.py`, ausência de duplicatas e de prazos em horas/dias.

### Carga 4 da base - cobertura de TODOS os 66 tipos de exame (2026-09-29)
- A base inicial passou de 48 para **331 itens**, agora com todos os 66 tipos do dropdown cobertos (3 a 6 itens por tipo). Seis módulos novos, um por grupo, importados no fim de `app/base_conhecimento_padrao.py` (`ITENS_PADRAO = ITENS_PADRAO + _G1 + ... + _G6`): `_g1` digestivo funcional/endoscópico (retossigmoidoscopia, enteroscopia, cápsula, ecoendoscopia, CPRE, manometrias, pHmetria, defecografia, testes respiratórios, colonografia), `_g2` ultrassom/angiotomografia/urotomografia/RM com sedação/enterografia/colangiorressonância, `_g3` radiografias contrastadas + cintilografias + PET-CT + densitometria, `_g4` cardiologia, `_g5` laboratório (curva glicêmica, hormônios, PSA, urina 24h, urina tipo 1, fezes, espermograma), `_g6` colposcopia, histeroscopia, Papanicolau, urodinâmica, cistoscopia, biópsias, broncoscopia, espirometria, polissonografia, EEG, retina, audiometria/BERA, nasofibro.
- Pesquisado por 6 agentes em paralelo com fontes reais abertas (hospitais, laboratórios, órgãos públicos), texto reescrito, sem prazos/horas/doses, sem "confirme com o médico", sem ponto e vírgula. Origem "internet", NÃO revisados, insert-only (entram no próximo deploy via `migrar_banco.py`).
- **Verificação feita pelo assistente**: todos os nomes de tipo existem, nenhuma pergunta duplicada, nenhum dígito/"horas"/"dias"/"R$"/ponto e vírgula nos textos novos, formato (tipo, pergunta, resposta, (fonte, url)) ok, py_compile ok. **Não executado com Flask.**
- **REVISÃO HUMANA PRIORITÁRIA** (fonte única ou fraca, alguns trechos são conhecimento geral e não da fonte): Enterografia, Colonografia, Enteroscopia (fonte portuguesa), Ecoendoscopia e CPRE (sinais de alerta e sedação inferidos), pHmetria/manometrias/cápsula/hidrogênio expirado (uma página só), US pélvico e transvaginal, RM com sedação (dirigir depois é conduta geral), Angiotomografia (metformina), Trânsito intestinal, EED, Densitometria, Cintilografia óssea/renal, Urografia (alergia a contraste), PET-CT, Eco de estresse, Cateterismo, Tilt test, urina 24h, Dosagens hormonais, PSA, sangue oculto/calprotectina, Espermograma, Papanicolau, Histeroscopia, Colposcopia, Nasofibro, Audiometria/BERA, Retina/angiofluoresceinografia. Como todos entram "não revisados", use o filtro da tela do dono para revisar por tipo antes de ligar a base em produção. Atenção a `g6`: usa 8 nomes de fonte mas 17 URLs (um nome cobre várias páginas).
- **Risco a avaliar**: com 331 itens a busca por palavra-chave tem mais chance de casar com item de tipo diferente do exame? NÃO - a busca sempre filtra pelo tipo do preparo do médico, então só compete com os itens do mesmo tipo. Ainda assim, recalibrar limiares com "Testar busca".

### Roteiro de validação (2026-09-29)
- Criado `ROTEIRO_VALIDACAO_BASE.md` na pasta do projeto: ordem dos testes, conferência em dev, calibração da busca, como ligar os interruptores aos poucos, checklist de produção e passos do PR `dev` -> `main` (manter o `render.yaml` da main).

### Carga 5 da base - ampliação parcial (2026-09-30)
- Pedido do Silvan: trazer o máximo possível de perguntas por exame. Onze agentes pesquisaram em paralelo (`app/base_conhecimento_padrao_g7.py` a `_g17.py`), mas **bateram no limite de uso da sessão e foram cortados no meio**. Os arquivos ficaram sem o `]` final: recuperei o que estava escrito (cortando no último item completo), filtrei pelas regras do projeto (tipo existente, sem dígitos/"horas"/"dias"/ponto e vírgula/"consulte o médico", sem duplicata) e integrei `_g7`, `_g8`, `_g9`, `_g10`, `_g11`, `_g12`, `_g13`, `_g15`, `_g16` no fim de `base_conhecimento_padrao.py`.
- Resultado: base foi de 331 para **806 itens** (colonoscopia de 15 para 40). Foram descartados 10 itens que violavam as regras ou repetiam pergunta.
- **Lacunas**: `_g14` (sangue, curva glicêmica, hormônios, PSA, urina 24h) e `_g17` (espirometria, polissonografia, EEG, retina, audiometria, nasofibro) NÃO foram gerados. Nos demais grupos, só os primeiros tipos de cada arquivo foram escritos antes do corte: vários tipos seguem com poucos itens (ex.: pHmetria, manometria anorretal, angiotomografia, cateterismo, colposcopia, broncoscopia). Refazer só esses tipos numa próxima rodada, em lotes menores.
- Arquivos antigos/originais dos agentes foram movidos para `_to_delete/` (sem permissão de apagar): pode excluir a pasta. Não commitar.
- Não executado com Flask; conferidos import, unicidade e regras de conteúdo.

### Correção de menu (2026-09-30)
- As abas "Tipos de exame" e "Base de conhecimento" só tinham sido adicionadas em `dono/_menu.html` (telas soltas). O painel principal (`dono/dashboard.html`) tem a própria lista de abas e não aparecia nada. Adicionados os dois links lá, antes de "Ferramentas". Lição: ao criar tela nova do dono, incluir nos DOIS lugares (`_menu.html` e a lista de abas do `dashboard.html`).

### Tipos de exame em ordem alfabética (2026-09-30)
- Pedido do Silvan: sempre em ordem alfabética, na área do dono e do médico. Novo helper `tipos_exame_ordenados(apenas_ativos=False)` em `app/models.py` (ignora acentos/maiúsculas) usado em `routes_dono` (lista de tipos e filtros/dropdowns da base), `routes_medico` (`_tipos_exame_ativos` do cadastro de preparo e `_tipos_exame_da_especialidade` da Base compartilhada). A coluna `TipoExame.ordem` segue existindo mas não define mais a exibição. Sempre usar o helper em listas novas.

### Telefone obrigatório para médico (2026-09-30)
- Pedido do Silvan. No cadastro público (`auth.cadastro`) o telefone JÁ era obrigatório (front `required` e back-end), para todos os papéis - o comentário antigo "campo opcional" em `routes_auth.py` está desatualizado. A lacuna era **Meus dados**: dava para apagar o telefone. Agora `auth.meus_dados` recusa telefone vazio quando a conta é de médico e o campo tem `required` no HTML para médico. Dono e secretária continuam podendo deixar em branco ali. Médicos antigos sem telefone só são cobrados quando forem salvar Meus dados. Sem teste novo (não executado).

### Boas-vindas do médico: popup + sininho (2026-09-30)
- Pedido do Silvan: ao concluir o cadastro do MÉDICO, aparece um popup de boas-vindas (modal Bootstrap em `base.html`, uma única vez) e as mesmas mensagens ficam no sininho. O texto diz que as instruções do sistema estão no sininho.
- Novo `app/boas_vindas.py` (título, texto, passo a passo e `criar_notificacoes_boas_vindas`). `auth.cadastro`: só para `papel == "medico"` cria 2 `Notificacao` (tipo `boas_vindas`: "Bem-vindo(a) ao MedIA!" -> dashboard, e "Primeiros passos no MedIA" -> `medico.primeiros_passos`, com o passo a passo) e marca `session["mostrar_boas_vindas"]`; um context processor de `routes_auth` consome o marcador e entrega `popup_boas_vindas` ao template. Falha nessa parte nunca derruba o cadastro (cai no flash antigo). Secretária continua com o flash "Conta criada com sucesso".
- A mensagem de WhatsApp de boas-vindas (fluxo existente) não mudou.
- **Teste**: `test_boas_vindas_medico.py` (sem seed). NÃO executado (sem Flask no ambiente do assistente). Atenção: o teste assume a rota `/equipe/` (dashboard) e os campos de endereço do cadastro, ajustar se algo divergir.
- No sininho a mensagem aparece truncada em uma linha: o passo a passo completo abre ao clicar (leva a Primeiros passos).

### Cadastro de preparo: especialidade, filtro de tipos e "Não encontrei meu exame" (2026-09-30)
- Pedido do Silvan (o Excel citado na conversa era o PDF: a importação lê PDF direto; não mexi nela). Em `preparo_modelo_form.html`, para MÉDICO: novo select **"Sua especialidade"** (pré-preenchido; ao salvar atualiza `Usuario.especialidade` se for valor da lista, via `_atualizar_especialidade_do_medico`) e o dropdown **"Tipo de exame"** passa a ser **filtrado por essa especialidade** no navegador (tipos sem especialidade definida aparecem sempre; checkbox "Mostrar exames de todas as especialidades"). Servidor não impede escolher tipo de outra especialidade. Secretária vê a lista completa, sem o campo de especialidade.
- Nova opção final **"Não encontrei o meu exame na lista"** (`value="outro"`) que abre o campo "Qual é o exame?". O preparo é salvo normalmente, SEM tipo, e cria (ou reaproveita a pendente de mesmo nome) uma `TipoExameSugestao` (tabela nova, com especialidade e autor) ligada por `PreparoModelo.tipo_exame_sugestao_id` (ALTER em `migrar_banco.py`). Enquanto pendente a base não é usada nesse preparo.
- **Dono** (`/dono/tipos-exame`): cartão "Exames que médicos não encontraram na lista" com **Criar tipo** (nome e especialidades editáveis, pré-preenchidos com os do médico), **Ligar a um tipo existente** ou **Rejeitar**; criar/ligar apontam automaticamente os preparos pendentes para o tipo. Selo com o número de pendências na aba "Tipos de exame" (menu e dashboard, via context processor).
- Excluir médico: sugestões ficam (autoria vira só texto).
- **Teste**: `test_tipo_exame_nao_encontrado.py` (novo, sem seed). NÃO executado (sem Flask no ambiente do assistente).
- **ATENÇÃO - testes antigos**: o cadastro (`/cadastro`) hoje exige telefone, CEP/endereço completo e confirmação de senha. Vários testes antigos do repositório (ex.: `test_licenca_medico.py`) postam cadastro sem esses campos e provavelmente já falham. Nos testes novos que escrevi (`test_licenca_gerar_link_medico`, `test_tipos_exame`, `test_base_conhecimento`, `test_base_sugestoes`) acrescentei um `EXTRA_CADASTRO` com esses campos. Vale conferir a regressão dos antigos.

## WhatsApp: valida o dígito verificador do CPF na hora

- `app/whatsapp_conversa.py`: ao receber o CPF, se o dígito verificador não confere (`validar_cpf`), responde `MENSAGEM_CPF_DIGITO_INVALIDO` e não pede a data. Não consulta o banco para dizer se o CPF existe (sem vazar cadastros).
- Exceção: CPF inválido que já esteja salvo em algum paciente antigo (`_cpf_ja_cadastrado`) segue o fluxo normal, para não trancar ninguém.
- Não conta como tentativa de identificação (o limite de 3 continua só para CPF+data que não batem).
- Testes: `test_whatsapp_identificacao.py` (novo caso com dígito errado) e `test_whatsapp_clara_itens_6_7_9.py` passaram a usar o CPF válido inexistente 529.982.247-25 no lugar de 111.111.111-11. Não executados (sem Flask aqui).

## Correção: especialidade e tipo de exame não apareciam após importar PDF

- A tela de revisão da importação de PDF (`preparo_modelos_importar_xlsx`, render direto em `routes_medico.py`) não passava `tipos_exame` ao template, então o bloco inteiro (especialidade, tipo, "Não encontrei") sumia. Agora passa `tipos_exame=_tipos_exame_ativos()`. As outras três telas (novo, erro de POST, editar) já passavam.
- Se mesmo assim não aparecer em dev, conferir se há tipos de exame ativos cadastrados (`/dono/tipos-exame`).

## Sessão de 2026-10-01 (pelo celular): revisão estática, testes de cadastro, aviso de exames pendentes e carga 6 de colonoscopia

### Ambiente de trabalho desta sessão
- `device_bash` funcionou (shell Linux com a pasta `C:\app\media\src` montada), mas **sem Flask e sem acesso ao PyPI** (proxy 403). Nenhum teste `test_*.py` foi executado. Só foram feitas checagens estáticas: `py_compile` de todos os `.py` (ok), conferência de imports `from app.x import y` (nenhum quebrado), parse Jinja das telas alteradas (ok). **Rodar `.\rodar_testes.ps1` no PowerShell continua pendente.**

### Testes antigos de cadastro atualizados (6 arquivos)
- O cadastro público exige telefone, CEP/endereço e `senha_confirmacao`. Seis testes postavam `/cadastro` sem esses campos: `test_licenca_medico.py`, `test_licenca_pagamento_valor_e_gateway.py`, `test_licencas_aplicar_valor_padrao.py`, `test_medico_independente.py`, `test_painel_agenda_do_medico.py`, `test_pix_licenca.py`.
- Cada um ganhou o bloco `EXTRA_CADASTRO` (igual ao dos testes novos) e as chamadas `client.post("/cadastro", data={**EXTRA_CADASTRO, ...` . Verificações não mudaram. A chamada de `test_medico_independente.py` que testa cadastro vazio foi deixada como estava de propósito.
- Os outros arquivos da lista inicial de 14 usam `/cadastro-paciente` ou a decisão de cadastro da equipe e não precisavam de mudança. Todos compilam. **Não executados.**

### Aviso de exames pendentes no painel do dono + exportação
- Fluxo combinado com o Silvan: quando o médico cadastra um preparo com "Não encontrei o meu exame", o dono é avisado e as perguntas e respostas desse exame são pesquisadas numa sessão com o assistente.
- **O sininho só existe para médico/secretária** (`current_user.is_staff` em `base.html`), então o aviso ficou como **faixa amarela no topo do `dono/dashboard.html`** (usa `tipos_sugeridos_pendentes`, já existente) com botão "Ver pendências".
- Nova rota `dono.tipos_exame_pendencias_txt` (`GET /dono/tipos-exame/pendencias.txt`, só dono, só leitura): texto simples com nome, especialidade, preparos aguardando e data. Botão "Exportar pendências (texto para copiar)" no cartão de `dono/tipos_exame.html`.
- Arquivos: `app/routes_dono.py`, `app/templates/dono/dashboard.html`, `app/templates/dono/tipos_exame.html`.
- **Pendente (decisão do Silvan)**: fila para tipos que EXISTEM mas têm base fraca. Recomendação do assistente: mínimo de **10 itens por tipo** (hoje não há tipo entre 7 e 17 itens, então qualquer corte nessa faixa dá o mesmo resultado), aviso uma vez por tipo, valor num único ponto do código. Ainda não implementado.

### Carga 6 da base: colonoscopia chegou a 100 itens
- Novo `app/base_conhecimento_padrao_g18.py` (60 itens) importado em `base_conhecimento_padrao.py` (`_G18`). Colonoscopia: 40 -> 100. Base total: 806 -> 866 itens. Entram no próximo deploy via `migrar_banco.py`, como origem "internet", **não revisados**, ativos.
- Pesquisa por 4 agentes em paralelo, cada item conferido em página aberta com URL exata. Cortados 10 de cerca de 70: regras de hospital específico apresentadas como gerais, conduta de medicamento sem fonte forte e itens de menor valor. Três itens usavam "dias" e foram reescritos. Validado: sem dígitos, ";", "horas", "dias", "R$", "consulte o médico" nem pergunta repetida; compila.
- **Revisão humana prioritária**: três itens de sinais de alerta pós-exame (febre, dor persistente, sangramento) vêm do blog Saúde Américas, a fonte mais fraca. Fontes como MD.Saúde, Dr. Derival, Berrini, Gastrocor e Progastro são de clínicas ou portais. Não foram confirmados em fonte aceitável: hemorroida, crianças, aparelho auditivo/lentes, dieta vegetariana, diarreia crônica.
- Esclarecimento: `revisado` NÃO é usado pela busca (ela filtra só status ativo e tipo). Um item não revisado e ativo já pode alimentar o rascunho assim que o interruptor da base estiver ligado. O Silvan decidiu NÃO criar a regra "só itens revisados".

### Planilha descartada
- `faq_colonoscopia_220_itens.xlsx` (enviada pelo Silvan) foi analisada e descartada por decisão dele: 120 dos 220 itens eram cópias com "(Aspecto 2/3)", só 5 fontes em rodízio com link de página inicial, 146 itens com números ou prazos. Nada foi importado.

### Backups
- Cópias dos arquivos alterados (testes, `routes_dono.py`, templates, `base_conhecimento_padrao.py`, este handoff) ficaram fora do projeto, na pasta `bkp_testes` do usuário do shell da máquina.

## Bug corrigido: erro 500 ao apagar dados de teste de performance (2026-10-01)

- Sintoma (prints do Silvan, `media-dev`): `POST /dono/ferramentas/performance/limpar` -> "Internal Server Error". Log do Render: `psycopg.errors.ForeignKeyViolation: update or delete on table "usuarios" violates foreign key constraint "licenca_pagamentos_usuario_id_fkey" on table "licenca_pagamentos"` (Key id=19 ainda referenciada).
- Causa: `apagar_dados_teste` (`app/performance_teste.py`) apagava os médicos `perfteste` com um DELETE em massa, assumindo que eles não tinham histórico. Só que a tela de licença (dono ou médico) chama `garantir_meses_licenca` e cria `LicencaPagamento` para eles, então a premissa deixou de valer (mesmo tipo de FK do bug de excluir médico de 2026-09-29).
- Correção: antes de apagar os usuários de teste, apaga (ou desvincula) o que aponta para eles, por subconsulta de ids: `PushSubscription`, `LicencaPagamento`, `MensagemSuporte`, `Notificacao` (delete) e `ChamadaIA.usuario_id` (vira NULL). Imports ajustados no topo do arquivo. Compila. **Não executado**: sem Flask no ambiente do assistente e sem teste automatizado dessa função. Validar no `media-dev` depois do deploy (o app é Postgres, onde a FK é aplicada de verdade).
- Observação: a transação anterior falhou no meio, então nenhum dado foi apagado parcialmente (a rota só faz commit depois da função). Se aparecer outra FK diferente no log, a lista de dependentes a estender é a de `app/exclusao_usuario.py`.

## Sininho + "Primeiros passos": próximo passo depois de cadastrar o preparo (2026-10-01, pedido do Silvan)

- Antes só havia o aviso por WhatsApp (`enviar_preparo_cadastrado_whatsapp`, depende do template Meta `WHATSAPP_META_TEMPLATE_MEDICO_PREPARO_CADASTRADO` estar aprovado e configurado - sem ele o envio é pulado em silêncio). O sininho não recebia nada nesse momento.
- `app/routes_medico.py` (`preparo_modelos_novo`): depois do WhatsApp, e só quando quem cadastra é o PRÓPRIO médico, cria uma `Notificacao` tipo `preparo_cadastrado` ("Modelo de preparo cadastrado - próximo passo: crie um agendamento para o seu paciente de teste"), com link para `medico.agenda_novo`. Envolvida em try/except com rollback: falha ali nunca derruba o cadastro do preparo.
- `primeiros_passos()` + `medico/primeiros_passos.html`: novo item de checklist (só médico) "Agendar exame para o paciente de teste". Marcado como feito quando o médico já tem algum `Agendamento` próprio no escopo atual (`medico_id` = ele). Botão "Agendar agora"/"Agendar outro" -> `medico.agenda_novo`.
- Compila e o Jinja passa. **Não executado** (sem Flask no ambiente do assistente). Sem teste automatizado novo.
- Observação: o agendamento sintético que a tela "Testar IA" / o WhatsApp de teste cria para o médico também conta como "feito" no checklist, pois não há marcador que o distinga de um agendamento real.

### "Primeiros passos" de volta ao menu lateral (2026-10-01, pedido do Silvan)
- Para o usuário conseguir voltar ao checklist depois de sair da tela. `app/templates/base.html`: item "Primeiros passos" (`medico.primeiros_passos`, ícone `bi-list-check`) logo abaixo de "Meus dados". Desktop/tablet usa a classe `oculto_no_celular_do_medico` (secretária vê sempre) e há uma cópia `d-md-none` para o menu reduzido do celular do médico, logo abaixo da cópia mobile de "Meus dados". Isso reverte a decisão de 2026-09-10/11 que o havia tirado do menu (a ordem do menu definida na planilha do Silvan agora tem esse item na 3ª posição). Jinja parseia, **não executado** no navegador.

### Menu do celular do médico igual ao do sistema web (2026-10-01, pedido do Silvan)
- Pedido: organizar os menus do "portal do médico" iguais ao sistema web (o Silvan escolheu "os dois": portal de atendimento rápido e menu do celular). O Portal de atendimento (`portal/atendimento.html`) já estende `base.html`, então usa a mesma barra lateral - o ajuste foi no menu do celular, que era reduzido.
- `app/templates/base.html`: `oculto_no_celular_do_medico` agora é vazio, ou seja, nenhum item fica escondido no celular. Removidas as cópias `d-md-none` de "Meus dados", "Primeiros passos", "Pacientes" e "Agendar exame" (que ficavam fora de ordem). Ordem única (desktop e celular): Painel, Meus dados, Primeiros passos, Base compartilhada, Exames & preparo, Pacientes, Agendar exame, Meus exames agendados, Portal de atendimento rápido, Últimas respondidas, Base de conhecimento, Grupos de trabalho, Fale com a gente, Minha licença.
- Única exceção deliberada: "Exames & preparo" no celular continua levando a `medico.preparo_modelos_aviso_mobile` (explica que o cadastro manual completo é pela versão web e permite importar PDF), mas agora na MESMA posição do menu (cópia `d-md-none` logo após a versão desktop). Revisa a decisão de 2026-09-10/25 de manter o menu reduzido no celular. Jinja parseia, **não verificado no navegador**.

### Renomeação: "Meu FAQ" e "FAQ do MedIA" (2026-10-01, pedido do Silvan)
- Os dois "conhecimentos" eram confundidos. Agora: **Meu FAQ** = FAQ do próprio médico/grupo (`medico.faq_lista`, tabela `faq_itens`, antes "Base de conhecimento" no menu do médico). **FAQ do MedIA** = base global da plataforma, a "terceira IA" (`BaseConhecimentoItem`; no menu do médico era "Base compartilhada", e é a aba "Base de conhecimento" do painel do dono).
- Só texto exibido mudou (rotas, endpoints, tabelas e nomes de arquivo intactos): `base.html` (itens do menu), `medico/base_compartilhada.html` e `medico/faq_lista.html` (título e cabeçalho), `medico/perguntas.html` (coluna, alertas, badge "FAQ do MedIA diverge" e a frase sobre o "seu FAQ"), `dono/_menu.html` e `dono/dashboard.html` (nome da aba), mensagens em `routes_medico.py` (flash) e `routes_dono.py` (título e texto da notificação de sugestão).
- Deixado como estava de propósito: o cabeçalho da tela do dono continua "Base de conhecimento (terceira IA)" (um teste confere esse texto em `test_base_conhecimento.py`). `test_base_integracao_chat.py` foi ajustado para procurar "FAQ do MedIA" na tela de perguntas. Notificações antigas já gravadas mantêm o texto antigo. Compila e Jinja parseia, **não executado**.

- Ordem do menu ajustada (mesmo dia): "FAQ do MedIA" (só médico) agora fica logo ABAIXO de "Meu FAQ" (antes ficava depois de "Primeiros passos"). Ordem atual: Painel, Meus dados, Primeiros passos, Exames & preparo, Pacientes, Agendar exame, Meus exames agendados, Portal de atendimento rápido, Últimas respondidas, Meu FAQ, FAQ do MedIA, Grupos de trabalho, Fale com a gente, Minha licença.

### Menu do dono nos moldes do médico: barra lateral (2026-10-01, pedido do Silvan)
- Antes o dono navegava por abas horizontais (`dono/_menu.html` nas telas soltas e a `nav-tabs #donoTabs` do `dono/dashboard.html`). Agora tem a MESMA barra lateral em gaveta do médico (botão hambúrguer no cabeçalho).
- `app/templates/base.html`: nova variável `mostrar_sidebar` (staff OU dono) controla a barra, o botão e o script da gaveta; dentro da barra, `{% if current_user.is_dono %}` renderiza a lista do dono e `{% else %}` mantém a do médico/secretária intacta. Itens do dono: Visão geral, Usuários, Grupos, Licenças, Mensagens (badge de novas), Anúncios, Tipos de exame (badge de pendentes), FAQ do MedIA, Custo de IA, Configurações, Ferramentas, Meus dados.
- Visão geral, Usuários, Grupos, Custo de IA e Configurações continuam sendo abas da própria `dono/dashboard.html`: os links da barra levam a `dono.dashboard#painel-...`. A barra de abas do dashboard ficou escondida (`d-none`, mantida porque o script usa os botões) e o script ganhou o evento `hashchange` (clicar em outro item estando no dashboard troca a aba, marca o item ativo e fecha a gaveta). `dono/_menu.html` agora não renderiza nada (continua incluído pelas telas soltas).
- `app/routes_dono.py`: o context processor `_injetar_sugestoes_tipos_exame` passou a fornecer também `mensagens_suporte_novas` em todas as telas do dono (antes só o dashboard passava).
- Compila e Jinja parseia, nenhum teste existente confere o texto das abas. **Não verificado no navegador**: conferir gaveta no celular e no desktop, o item ativo nas telas soltas e a troca de aba pelo menu.

### Checklist de validação da sessão de 2026-10-01 (nada abaixo foi executado - sem Flask no ambiente do assistente)
1. No PowerShell, `.\rodar_testes.ps1` (suíte inteira) e conferir principalmente: os 6 testes de cadastro editados, `test_base_integracao_chat.py` (texto "FAQ do MedIA"), `test_base_conhecimento.py` (cabeçalho "Base de conhecimento (terceira IA)" mantido), e os testes novos da base (`test_tipos_exame`, `test_base_*`, `test_tipo_exame_nao_encontrado`, `test_boas_vindas_medico`).
2. Depois do deploy no `media-dev` (se a versão antiga persistir, Manual Deploy com limpeza de cache de build): apagar dados de teste em Ferramentas > Performance (fix da FK de `licenca_pagamentos`); cadastrar um preparo como médico e ver a notificação no sininho e o item novo em "Primeiros passos"; conferir o menu do médico (desktop e celular) e a barra lateral do dono (gaveta, item ativo, troca de aba, contadores); ver a faixa amarela e o botão "Exportar pendências" para o dono.
3. Revisar na tela do dono ("FAQ do MedIA") os itens novos de colonoscopia, principalmente os 3 de sinais de alerta pós-exame (fonte mais fraca).
4. Conferir se `WHATSAPP_META_TEMPLATE_MEDICO_PREPARO_CADASTRADO` está aprovado e configurado no Render (sem ele o aviso por WhatsApp é pulado em silêncio).

### Pendências abertas (decisões ou trabalho futuro)
- Fila de tipos de exame com base fraca (mínimo sugerido de 10 itens por tipo, aviso uma vez por tipo) - aguardando o Silvan confirmar.
- Cargas pendentes da base: `_g14` (sangue, curva glicêmica, hormônios, PSA, urina de 24 horas) e `_g17` (espirometria, polissonografia, EEG, retina, audiometria, nasofibro), e tipos com poucos itens. O fluxo combinado agora é por demanda: o dono vê a faixa de pendências, exporta a lista e traz para uma sessão do assistente, que pesquisa com fontes reais e entrega em módulo `_gNN`.
- Sininho para o dono (hoje só médico/secretária têm) - não feito, mudaria o cabeçalho de todas as telas.
- Diagnóstico do push no iPhone (Fatia 8 do PWA) segue sem resolução; Fatia 6 (desacoplar conta de Grupo) segue em andamento.

### Backups desta sessão
- Cópias dos arquivos antes de cada edição ficaram na pasta `bkp_testes` do usuário do shell da máquina (subpastas `ren` e `dono` para as rodadas de renomeação e do menu do dono). Não fazem parte do repositório.

## Sessão de 2026-10-14 (Claude Code na nuvem): suíte de testes executada pela primeira vez - 79/79 passando

### Ambiente
- Pela primeira vez o ambiente do assistente conseguiu instalar o `requirements.txt` (PyPI liberado) e rodar a suíte inteira de verdade, com SQLite descartável por arquivo (mesmo esquema do `rodar_testes.ps1`).

### Por que quase tudo falhava
- **`rodar_testes.ps1` não rodava o `seed.py`**: os testes dependem dos dados de demonstração (João, Clínica Vitória, Dr. Carlos...). Sem eles, 67 de 80 falhavam. O script agora roda `python seed.py` antes de cada arquivo (o `.env` não atrapalha: `load_dotenv()` não sobrescreve o `DATABASE_URL` já definido pelo script). Com o seed: 48/80.
- Os testes `test_exclusao_usuario.py` e `test_meus_dados.py` precisam de banco VAZIO - agora chamam `resetar_banco(db)` no início (funcionam com ou sem seed).

### Bugs reais do sistema encontrados e corrigidos
1. **`app/ia_preparo.py`**: quando a chamada a uma IA de chat dava erro (queda de rede, timeout), `_perguntar_claude`/`_perguntar_chatgpt`/`_perguntar_gemini` devolviam 3 valores, mas `_tentar_provedor` espera 4 - o resultado era `ValueError` em vez de cair para a IA reserva/FAQ. Agora devolvem `(None, None, False, False)`. Reproduzido antes e depois com uma IA falsa que levanta `TimeoutError`; `test_ia_sem_sentido.py` ganhou essa checagem.
2. **`app/templates/dono/base_conhecimento.html`**: o "Testar busca" do FAQ do MedIA (tela do dono) dava **erro 500 sempre que um tipo de exame era escolhido** - o template usava `request.args.get('teste_tipo', type=int)`, e `int` não existe no Jinja. Agora compara como texto (`t.id|string`).

### Testes atualizados (comportamento do sistema mudou de propósito, testes não acompanharam)
- CPFs inválidos nos cadastros (`111.222.333-97` e outros) - trocados por CPFs válidos; os cadastros dos dois smoke tests ganharam os campos obrigatórios (telefone, CEP, endereço, confirmação de senha).
- Quem tem vínculo com mais de um grupo (Dr. Carlos, secretária do Grupo Saúde) precisa escolher o grupo em `/equipe/clinica` antes de usar a área de equipe - vários testes não faziam isso e o pedido nunca chegava na rota.
- Regras novas refletidas nos testes: FAQ consultada antes da IA (2026-09-11); "Oi" é conversa social (2026-09-24); gatilho "1" removido (2026-09-14); geração em massa de cobranças só cria as linhas, sem link nem Pix, e ignora médico em trial (2026-09-29); importação de preparo só por PDF; menu na ordem de 2026-10-01; badge "FAQ do MedIA diverge"; funções da IA com 4 valores de retorno.
- Telas que agora repetem a pergunta do paciente (balão do chat/histórico): as checagens de "a resposta não aparece" passaram a ignorar o texto da própria pergunta.
- `test_smoke_final.py` era uma cópia antiga do `test_smoke.py` (com as regras de antes de 2026-09-11) - apagado (ver decisões abaixo).
- Outros ajustes só de teste: objetos SQLAlchemy usados fora do `app_context` (ids guardados antes), mock de busca devolvendo item de outra sessão, vetor falso de embedding perto demais do limiar 0,70, "na hora" (= imediatamente) confundido com prazo na checagem de texto da base.

### Decisões do Silvan na mesma sessão (implementadas) - suíte: 79/79 passando
1. **Busca do FAQ do MedIA ignora a palavra "exame" quando o tipo de exame já está definido** (`app/base_conhecimento.py`, `_PALAVRAS_GENERICAS_EXAME`): "posso dirigir depois do **exame**" agora acha "Posso dirigir depois da colonoscopia?". Antes, "depois" é STOPWORD em `app/faq_engine.py`, sobrava {dirigir, exame}, e "exame" nunca casava com o nome do exame (0,5, abaixo do limiar 0,6). Sem tipo de exame, nada muda.
2. **Resposta pronta de medicamento não casa mais por palavra genérica** (`app/faq_engine.py`, `_PALAVRAS_GENERICAS_MEDICAMENTO` = medicamento/remédio/medicação, removidas do nome e da categoria antes de comparar): antes "Posso tomar esse medicamento nimesulida?" recebia a resposta pronta sobre suspender o Clopidogrel (categoria "medicamento antiplaquetário", nota 0,5 = limiar) - e, com a aprovação geral desligada, ia direto ao paciente. Continuam funcionando: "meu antiplaquetário?" -> Clopidogrel, "o remédio Xarelto?" -> Xarelto. Checagens novas no fim de `test_medicamento_nao_cadastrado_revisao.py`.
3. **`test_smoke_final.py` apagado** (era idêntico ao `test_smoke.py`). As menções a ele nas seções antigas deste documento ficam como registro histórico.

## Aviso de agendamento por WhatsApp: "digite o seu CPF" (2026-10-15, pedido do Silvan)

- Pedido: terminar o aviso de agendamento com "Para começar a tirar dúvidas, digite o seu CPF", SEM mexer no template aprovado na Meta. Como o texto do template é fixo e só as variáveis mudam, a frase não pode ir no fim - o Silvan escolheu a opção de colocá-la junto da data, na última variável (`{{3}}`).
- `app/whatsapp_envio.py` (`enviar_agendamento_criado_whatsapp`): `{{3}}` passa a ser "dd/mm/aaaa às HH:MM. Para começar a tirar dúvidas, digite o seu CPF" (sem quebra de linha - a Meta recusa variável com "\n"). Resultado: "...foi agendado para 16/10/2026 às 11:00. Para começar a tirar dúvidas, digite o seu CPF. Salve este número: é por aqui...". O texto livre (usado só sem template) troca o antigo 'Digite "oi"...' pela mesma frase, no fim.
- Conferido: mandar o CPF como PRIMEIRA mensagem funciona (o robô já pede a data de nascimento em seguida).
- Se um dia o template ganhar uma versão com essa frase no fim, voltar a mandar só a data no `{{3}}` (comentário no código).
- **Atenção (achado, não mexido)**: `APP_URL_PUBLICA` não está na lista de variáveis do `media-prod` no `render.yaml`. Sem ela, os links do preparo público (WhatsApp) e das notificações apontam para `https://media-dev.onrender.com` (padrão do código), mesmo em produção. Conferir no Render (media-prod → Environment) se está definida como `https://media.med.br`.

## Cadastro público: "Médico(a)" vem selecionado por padrão (2026-10-19, pedido do Silvan)

- `app/templates/auth/cadastro.html`: no campo "Você é médico(a) ou secretário(a)?", Médico(a) passou a ser a primeira opção e já vem selecionada (antes era Secretário(a)). Como o script da página roda ao carregar, os campos de médico (especialidade, CRM, data de nascimento) já aparecem de cara. A opção Secretário(a) continua existindo.
- Mesma data: a seção "Respostas para o paciente" (interruptor "Exigir minha aprovação...") só aparece quando o papel é Médico(a) - some ao trocar para Secretário(a) (mesma função `atualizarCampoCrm()` do template). No servidor (`routes_auth.cadastro`), a escolha só é gravada para médico; secretária fica com o padrão do modelo (exigir aprovação). Conferido no navegador (Chromium) e nos testes de cadastro.
- Mesma data: **campo "Especialidade" retirado do cadastro público**. O médico informa no 1º "Novo modelo de preparo" (campo "Sua especialidade", que grava no cadastro dele) ou em Meus dados. Sem especialidade: a tela de preparo mostra todos os tipos de exame; o "FAQ do MedIA" do médico fica vazio com o aviso "Informe sua especialidade em Meus dados"; uma sugestão de "Não encontrei o meu exame" chega ao dono como "não informada". Respostas aos pacientes (chat/WhatsApp) não dependem disso - a busca usa o tipo de exame do preparo. `routes_auth.cadastro` grava `especialidade = None`; `test_base_sugestoes.py` e `test_tipo_exame_nao_encontrado.py` passaram a gravar a especialidade direto no banco. Suíte: 79/79.
- Discutido e NÃO feito (o Silvan cancelou): deixar o cadastro público só para médico e cadastrar a secretária apenas por dentro do sistema (Grupos de trabalho -> Convidar -> "criar conta nova", que já existe).

## Login com Google - só equipe (2026-10-19, pedido do Silvan)

**Decisões do Silvan**: só para a equipe (médico, secretária, dono) - paciente continua com CPF + data de nascimento. Quem se cadastra pelo Google NÃO precisa criar senha (pode criar depois).

**Como funciona** (`app/login_google.py`, biblioteca `Authlib==1.3.2`, OpenID Connect só com nome e e-mail):
- Botão "Entrar com Google" no login e "Cadastrar com Google" no cadastro.
- Entrar: acha a conta pelo `Usuario.google_sub` (identificador fixo da conta Google) ou, na 1ª vez, pelo MESMO e-mail (não paciente) e já liga as duas. Sem conta -> cadastro público com nome e e-mail preenchidos (e-mail travado - vale o que o Google confirmou, o do formulário é ignorado), sem campos de senha.
- Só aceita e-mail que o Google marca como verificado. Conta desativada não entra.
- Meus dados: bloco "Conta Google" para ligar (pode ser outro e-mail, ex.: cadastro com e-mail da clínica) ou desligar (só quem tem senha, para não ficar sem acesso).
- Sem senha: "Meus dados" e "Criar senha" pedem "Confirmar com Google" (mesma janela de 15 minutos da confirmação por senha). Depois de criar a senha, entra também com CPF + senha.
- Sem `GOOGLE_CLIENT_ID`/`GOOGLE_CLIENT_SECRET` o recurso fica desligado (botões não aparecem).
- Banco: coluna `usuarios.google_sub` + índice único `uq_usuarios_google_sub` (`migrar_banco.py`). Testado num Postgres local: banco montado com a versão da `main` + migração nova rodada 2x.
- Endereço de volta do Google: `/login/google/retorno`, montado com https por trás do proxy do Render (cabeçalho X-Forwarded-Proto) - conferido.
- Testes: `test_login_google.py` (25 checagens, respostas do Google simuladas). Suíte: 80/80.

**Tela de login reorganizada (2026-10-20, pedido do Silvan)**: um botão só, **"Continuar com Google"**, no topo, para entrar E criar conta ("Já tem conta? Você entra direto. Primeiro acesso? Você completa o cadastro em seguida."). Abaixo, "ou entre com CPF e senha" e o formulário. O link de cadastro virou "Ainda não tem conta? Criar conta com e-mail e senha" (o caminho SEM o Google). Saiu o texto técnico "Conforme o BBP...". No cadastro, o botão também se chama "Continuar com Google". Sem as chaves do Google, a tela volta a ser só CPF + senha.

**Pendências do Silvan (configuração no Google, ~20 min)**:
1. console.cloud.google.com -> criar projeto (ex.: "MedIA").
2. "Google Auth Platform" (antiga "Tela de consentimento OAuth"): tipo **Externo**, nome do app MedIA, e-mail de suporte, domínio autorizado `media.med.br`. Escopos: só `openid`, `email`, `profile`. Enquanto estiver em modo **Teste**, só os e-mails cadastrados como "usuários de teste" conseguem entrar - para produção, **publicar o app** (pede logo, link da política de privacidade e domínio verificado).
3. "Clientes" (Credenciais) -> criar ID do cliente OAuth do tipo **Aplicativo da Web**, com estes **URIs de redirecionamento autorizados**:
   - `https://media.med.br/login/google/retorno`
   - `https://dev.media.med.br/login/google/retorno`
   - `https://media-dev.onrender.com/login/google/retorno`
4. Copiar o ID do cliente e a chave secreta para o Render -> Environment: `GOOGLE_CLIENT_ID` e `GOOGLE_CLIENT_SECRET` (primeiro no `media-dev`, depois no `media-prod`). A chave secreta nunca deve ir para o repositório nem ser colada em conversa.

## Página de apresentação em media.med.br (2026-10-20, pedido do Silvan)

- Quem abre `media.med.br` SEM estar logado agora vê uma página de apresentação (antes ia direto para o login). Quem está logado continua indo direto para o painel. `index()` em `app/__init__.py` + `app/templates/site/inicio.html` (página própria, sem o menu do sistema, não estende `base.html`).
- Seções: topo (frase principal, botões "Criar conta grátis" -> /cadastro e "Já tenho conta" -> /login, exemplo ilustrativo de conversa no WhatsApp), como funciona (3 passos), por que usar (6 benefícios), perguntas frequentes, chamada final e rodapé (Entrar, Criar conta, Sou paciente).
- Os "X dias grátis" vêm de `PlataformaConfig.trial_dias` (mesmo número do cadastro).
- Decisões tomadas sem confirmação explícita (o Silvan só disse "pode criar"): SEM preço na página, SEM contato comercial (para não inventar e-mail/WhatsApp), texto escrito pelo assistente a partir do que o sistema faz. Revisar o texto e decidir preço/contato.
- Conferido no Chromium em 390px (celular) e 1280px (computador): sem rolagem lateral, FAQ abre.
- **Mesmo dia: texto do site reforça como o MedIA responde** (pedido do Silvan): título passou a "Você decide se quer revisar"; nova seção "Como o MedIA responde" (duas IAs conferindo uma à outra; FAQ do MedIA como conhecimento global sobre mais de 60 tipos de exame; revisão opcional - desligada, as IAs respondem sozinhas, mas medicamento fora do preparo e divergência da base sempre vão ao médico, como em `routes_paciente.chat`); passo 3, "Você no controle" e as perguntas frequentes "A IA responde sozinha?" e "De onde vêm as respostas?" reescritos. **Atenção**: o site anuncia o FAQ do MedIA, mas o interruptor da base (`PlataformaConfig.base_conhecimento_ativa`) nasce DESLIGADO - ligar em produção (painel do dono -> FAQ do MedIA) antes de divulgar a página.
- **Mesmo dia: layout único do site público** (pedido do Silvan - login e cadastro pareciam outro sistema e não tinham como voltar ao site). Novo `app/templates/site/base_publico.html`: cabeçalho azul com o logo (clicar volta para o início), menu "Início / Entrar / Criar conta" e rodapé. Usado pela página de apresentação e pelas telas antes do login: `auth/login.html`, `auth/cadastro.html`, `auth/login_paciente.html`, `auth/login_paciente_escolher_clinica.html`, `auth/cadastro_paciente.html` (todas deixaram de estender `base.html`). Nas telas do paciente, menu e rodapé mostram só "Área do paciente" (sem "Criar conta", que é da equipe). O logo repetido dentro dos cartões virou título ("Entrar no MedIA", "Área do paciente"); o cadastro ficou mais largo no computador. O ano do rodapé vem de um context processor (`ano_atual`, `app/__init__.py`). Conferido no Chromium (celular e computador, sem rolagem lateral); suíte 80/80.

## Sistema na mesma paleta do site (2026-10-20, pedido do Silvan - barra do topo escura)

- `app/static/css/style.css`: o azul padrão do Bootstrap (#0d6efd) foi trocado pelo azul da marca (#1660B0; azul-escuro #0E3F78; fundo #f4f8fd) via variáveis do Bootstrap - botões, links, campos em foco, interruptores, abas, paginação, barras de progresso e o balão do chat mudam juntos em todas as telas. Verde/amarelo/vermelho (sucesso/alerta/perigo) não mudaram.
- `app/templates/base.html`: barra do topo (`.app-topbar`) e menu lateral (`.app-sidebar-marca`) no azul-escuro, logo branco, textos claros, botões "outline-light". Médico/secretária passaram a ver o logo também na barra do topo. No celular, nome da clínica, nome do usuário e "Trocar senha" somem da barra (continuam em Meus dados), para caber.
- Correção de layout encontrada no caminho: no celular, a coluna principal não encolhia (`min-width: 0` faltando) e o painel rolava 17px para o lado.
- Gráficos dos relatórios e a tela pública do preparo (link enviado ao paciente) também trocaram o azul antigo pelo da marca.
- Conferido no Chromium (secretária, dono e paciente; computador e celular). Suíte 80/80.

## Imagens guardadas para o site (2026-10-20, pedido do Silvan - usar depois)

Prints do sistema enviados pelo Silvan para colocar na página de apresentação (`site/inicio.html`) mais tarde. Ainda NÃO usados em nenhuma página:
- `app/static/img/site/importar-pdf-preparo.png` (505x390) - popup "Importar de um PDF" extraindo o preparo com IA ("Tentando extrair os dados com Gemini..."). Sugestão: ilustrar o passo 1 do "Como funciona" (Importe o seu preparo).
- `app/static/img/site/primeiros-passos.png` (1004x563) - tela "Primeiros passos" com o checklist (atalho na tela de início, modelo de preparo e exame, agendar exame para o paciente de teste). Sugestão: ilustrar o início rápido ou a chamada final ("Comece hoje, em poucos minutos").
- `app/static/img/site/revisao-resposta-portal.png` (798x490) - Portal de atendimento: pergunta "Posso tomar nimesulida?" com as sugestões do ChatGPT e do Claude e o rascunho final para o médico aprovar. Sugestão: ilustrar a seção "Como o MedIA responde" (duas IAs + revisão opcional). O nome do paciente no cabeçalho foi trocado por um fictício ("Ana Paula Ribeiro") a pedido do Silvan.
- Uso no template: `{{ url_for('static', filename='img/site/importar-pdf-preparo.png') }}`.
- Observação: o print do PDF cita o nome "Gemini" - se não quiser expor qual IA é usada na extração, recortar ou refazer o print antes de publicar.

## FAQ do MedIA também no Portal de atendimento rápido (2026-10-20, pedido do Silvan)

- Caso real: pergunta "Posso tomar nimesulida?" (colonoscopia) no Portal mostrava só ChatGPT/Claude. Motivos: (1) o Portal (`portal/atendimento.html`) nunca mostrava a base - só "Perguntas pendentes" mostrava; (2) a base de colonoscopia não tem item sobre nimesulida/anti-inflamatórios - o mais próximo ("Posso tomar meus remédios de rotina...") só casa "tomar" (0,5 < limiar 0,6); (3) não verificável daqui: interruptor da base no media-dev e tipo de exame do preparo "Colonoscopia com Picoprep e Manitol (Manhã)".
- Feito (decisão do Silvan): o modal do Portal mostra "Sugestão do FAQ do MedIA", com fonte e o mesmo aviso de divergência das Perguntas pendentes, SÓ quando a base encontrou algo. Sem resposta da base, não mostra nada (sem linha explicando o motivo - opção discutida e descartada pelo Silvan). Teste em `test_base_integracao_chat.py`. Suíte 80/80.
- NÃO feito (decisão do Silvan): carga de itens sobre anti-inflamatórios/analgésicos na colonoscopia.

## Política de Privacidade e Termos de Uso (2026-10-20, pedido do Silvan - exigidos pelo Google para publicar o login com Google)

- Novas páginas públicas: `/privacidade` (`site/privacidade.html`) e `/termos` (`site/termos.html`), no layout do site. Links no rodapé de todas as páginas públicas (inclusive as do paciente) e aviso no cadastro ("Ao criar a conta, você concorda com..."). Controlador, e-mail e data ficam num só lugar: `DADOS_LEGAIS` em `app/__init__.py` - controlador **Silvan Martins de Oliveira** (pessoa física, confirmado pelo Silvan), e-mail **privacidade@media.med.br**.
- Conteúdo escrito a partir do que o sistema faz de verdade: dados de equipe e pacientes (saúde = dado sensível), MedIA controlador dos dados da equipe e OPERADOR dos dados de pacientes (controlador = médico/clínica), IA recebe só o texto da pergunta + preparo + histórico (não recebe nome/CPF/nascimento/telefone - conferido no código), prestadores (Render/EUA, Anthropic, OpenAI incl. Whisper para áudio, Google Gemini e login, Meta/WhatsApp, Mercado Pago, ViaCEP), transferência internacional, segurança, direitos LGPD. Termos: MedIA não substitui o médico, responsabilidades, licença/trial, cancelamento. **É rascunho - recomendado revisar com advogado.**
- Teste: `test_paginas_legais.py`. Suíte 81/81.
- **Pendências do Silvan**: (1) criar o e-mail `privacidade@media.med.br` (sugestão: redirecionamento gratuito pelo ImprovMX para o Gmail - registros MX/TXT no DNS do domínio; conferir antes se já existe MX); (2) levar para produção (PR dev -> main); (3) no Google Auth Platform -> Branding: página inicial `https://media.med.br` (estava `/dono/`, que exige login), política `https://media.med.br/privacidade`, termos `https://media.med.br/termos`; remover o domínio autorizado `media-dev.onrender.com` (não dá para provar posse do onrender.com) e o URI de retorno correspondente; depois "Publicar app" em Público-alvo.

## E-mail privacidade@media.med.br e onde fica o DNS (2026-10-20)

- **O DNS do media.med.br é administrado na CLOUDFLARE** (servidores `angela.ns.cloudflare.com` / `woz.ns.cloudflare.com`), não no Registro.br - o Registro.br só aponta para a Cloudflare. Qualquer registro novo (e-mail, subdomínio, verificação do Google) é criado em dash.cloudflare.com -> media.med.br -> DNS -> Records. NÃO usar "Utilizar DNS do Registro.br" (tiraria o domínio da Cloudflare e derrubaria o site).
- `privacidade@media.med.br` = redirecionamento gratuito pelo **ImprovMX** (conta do Silvan) para `silmaroli@gmail.com`. Só RECEBE; responder "como" privacidade@ exigiria configurar envio. O alias pega-tudo (`*`) foi apagado. Registros na Cloudflare: MX `@` mx1.improvmx.com (10), MX `@` mx2.improvmx.com (20), TXT `@` `v=spf1 include:spf.improvmx.com ~all` - ImprovMX confirmou (verde). Não ativar também o "Email Routing" da Cloudflare (disputaria os MX).
- Zona DNS atual (7 registros antes do e-mail): `media.med.br` e `www` -> CNAME media-prod.onrender.com; `dev` -> CNAME media-dev.onrender.com; 3 CNAMEs `_...acm...` (validação antiga de certificado da AWS, inofensivos, podem ser apagados); **`qa.media.med.br` -> CNAME media-qa...sa-east-1.elasticbeanstalk.com (ambiente AWS abandonado)**.
- **Pendência de segurança**: se o ambiente `media-qa` do Elastic Beanstalk já foi apagado na AWS, apagar o CNAME `qa` na Cloudflare - apontamento para endereço da AWS que não existe mais permite que terceiros registrem o mesmo nome e assumam `qa.media.med.br` ("subdomain takeover").

## Login com Google publicado + base com vetores (2026-10-20)

- PR com site, privacidade/termos, paleta e FAQ no Portal mesclado e no ar em media.med.br (conferido pelo Silvan: site, rodapé com Privacidade/Termos e e-mail privacidade@ funcionando).
- Google Auth Platform: Branding com página inicial `https://media.med.br`, política `/privacidade`, termos `/termos`, só `media.med.br` como domínio autorizado, sem logotipo (logo exigiria verificação). App **publicado ("Em produção")**, tipo Externo. O limite de 100 usuários não se aplica (só escopos básicos openid/email/profile).
- FAQ do MedIA em produção: interruptor LIGADO, aprendizado LIGADO, provedor **OpenAI (embeddings)**. Os 866 itens estavam SEM vetor - com provedor de embeddings, `buscar_na_base` só considera itens com vetor do mesmo modelo e NÃO cai para palavra-chave, então a base ficava muda. O Silvan está calculando os vetores pelo botão (40 por clique, ~22 cliques). **Feito (mesmo dia, pedido do Silvan)**: "Calcular vetores de busca" calcula TODOS os pendentes num clique só - `app.base_conhecimento.calcular_vetores_pendentes`: lotes de 100 perguntas por chamada de API (`gerar_embeddings_em_lote`; OpenAI aceita até 2048 textos, Gemini até 100), commit a cada lote, limite de ~60s por clique (o 1º lote sempre roda; se o tempo acabar, avisa quantos faltam), lote com erro cai para item a item. Pendentes = sem vetor OU com vetor de outro modelo (`itens_sem_vetor_query`, usado também no aviso azul da tela). 866 itens = 9 chamadas. Teste: `test_base_vetores_lote.py`. Suíte 82/82. **Ainda não feito**: sem vetores, cair para a busca por palavra-chave (hoje a busca por sentido devolve vazio se nenhum item tiver vetor).

## Busca por sentido do FAQ do MedIA com o nome do exame (2026-10-20, pedido do Silvan)

- Calibração em produção (provedor OpenAI, limiar 0,70): "A colonoscopia dói" -> item certo (0,95), mas os 2 seguintes, fora do assunto, passaram com 0,71/0,70; "Posso tomar nimesulida?" -> nada (correto, não há item); "dá pra dirigir depois?" -> NADA, apesar de existir "Posso dirigir depois da colonoscopia?" (pergunta curta, sem o exame).
- Feito: `app.base_conhecimento._pergunta_com_exame` - na busca por sentido, com tipo de exame definido, o vetor da PERGUNTA do paciente é calculado sobre "Colonoscopia: dá pra dirigir depois?". Só a pergunta recebe o prefixo (os vetores dos itens não mudam - não precisa recalcular). Vale para chat, WhatsApp, aprendizado e "Testar busca". Busca por palavra-chave não muda. Testes em `test_base_conhecimento.py`. Suíte 82/82.
- NÃO verificado com a OpenAI real (ambiente do assistente sem acesso). Depois do deploy, repetir no "Testar busca": "dá pra dirigir depois?", "o remédio pra limpar o intestino não fez efeito", "nimesulida", "posso fazer o exame menstruada?", "posso levar meu filho junto?" - e então decidir o limiar (0,70 hoje; subir se aparecer item fora do assunto).
- Discutido e NÃO feito (decisão do Silvan): mostrar no "Testar busca" o item mais próximo mesmo abaixo do mínimo.

## Vetor dos itens do FAQ do MedIA com exame + pergunta + resposta (2026-10-20, pedido do Silvan)

- Teste em dev (tipo Colonoscopia, OpenAI, mínimo 0,70): "dá pra dirigir depois?" achou o item certo (0,88), "Posso fazer o exame menstruada?" também (0,80), "nimesulida" e "levar meu filho junto" não acharam nada (correto). Faltou "o remédio pra limpar o intestino não fez efeito" -> "O laxante não fez efeito...". Decisão: manter LIMIAR_EMBEDDING em 0,70.
- `app/base_conhecimento.py`: `texto_do_item_para_vetor(item)` = "Exame: pergunta" + quebra de linha + resposta, usado no cálculo em lote e em `atualizar_embedding_do_item` (antes era só a pergunta). A resposta traz as palavras do paciente ("intestino mal limpo") e o nome do exame deixa o item no mesmo formato da pergunta do paciente.
- `VERSAO_TEXTO_VETOR = "v2"` entra no nome do modelo (`openai:text-embedding-3-small:v2`): os vetores antigos passam a contar como pendentes, e um clique em "Calcular vetores" refaz tudo. Ao mudar o texto do vetor de novo, troque a versão.
- `app/routes_dono.py` (editar item): trocar o tipo de exame agora também recalcula o vetor, porque o nome do exame faz parte dele.
- Testes: `test_base_conhecimento.py` (vetores falsos pelo começo do texto + check do texto exame+pergunta+resposta) e `test_base_vetores_lote.py` (vetores da versão anterior contam como pendentes e o texto enviado). Suíte 82/82.
- Resultado em dev (867 vetores recalculados em 1 clique): 5 de 5 certos. Dirigir 0,81, laxante 0,77 (antes não achava), menstruada 0,74. Nimesulida, filho junto e "Qual o endereço da clínica?" não acharam nada. As notas caem um pouco porque a resposta "dilui" o vetor. Mínimo mantido em 0,70: subir para 0,75 perderia a menstruada.
- Em produção, depois do deploy: clicar uma vez em "Calcular vetores".

## Menu do dono "Configurações" caía na Visão geral (2026-10-20, relatado pelo Silvan em produção)

- Causa: em `app/templates/dono/dashboard.html`, o script que abre a aba pela âncora (`/dono/#painel-config`) rodava ANTES do `bootstrap.bundle.min.js` (que fica no fim do `<body>`, ver base.html). Dava "bootstrap is not defined", o script quebrava e nem o `hashchange` era registrado. Afetava todos os itens do menu lateral que apontam para abas do painel (Usuários, Grupos, Custo de IA, Configurações).
- Correção: o script roda dentro de `DOMContentLoaded`, o mesmo padrão de `auth/meus_dados.html`. Conferido no navegador (Playwright): cada item abre a aba certa, inclusive vindo de outra tela.

## Endereço travado depois do CEP (2026-10-20, pedido do Silvan)

- Antes, depois que o ViaCEP preenchia o endereço, Rua/Bairro/Cidade/UF continuavam editáveis. Agora ficam travados (readonly + bg-light) e só **Número e Complemento** são digitados.
- Exceções, para não impedir o cadastro (os campos são obrigatórios): campo que veio VAZIO do ViaCEP (CEP geral da cidade, sem rua nem bairro) continua editável; CEP não encontrado, ViaCEP fora do ar ou CEP alterado/apagado destravam tudo.
- Telas: `auth/cadastro.html`, `auth/meus_dados.html`, `medico/clinica_configuracoes.html` (função `travarEnderecoDoCep` em cada uma). ATUALIZAÇÃO (mesmo dia): o endereço pessoal da equipe saiu (LGPD, seção abaixo), então isso só vale hoje para "Dados da clínica". As telas de paciente (`auth/cadastro_paciente.html`, `paciente/meus_dados.html`, `medico/pacientes_form.html`) já tinham esses campos sempre somente leitura.
- Ao abrir "Meus dados" ou "Dados da clínica" com um endereço já salvo, os campos começam editáveis e só travam depois que o CEP for buscado de novo.
- Conferido no navegador (Playwright, ViaCEP simulado) nas 3 telas: CEP achado, CEP geral e CEP não encontrado. Suíte 82/82.

## LGPD: minimização dos dados pessoais (2026-10-20, pedido do Silvan - "seguir à risca a LGPD")

Levantamento: dados pedidos que o sistema não usava para nada. Removidos das telas, das rotas e dos modelos, e **apagados do banco**:
- **Equipe:** endereço pessoal (CEP, rua, número, complemento, bairro, cidade, UF). Era obrigatório no cadastro e não era usado: o Mercado Pago recebe só o e-mail e a nota fiscal usa os dados da clínica.
- **Paciente:** e-mail (o login é CPF + nascimento e as mensagens vão pelo WhatsApp), endereço e contato de emergência (dado de terceiro). Só apareciam na ficha.
- **Mantidos, com finalidade:** CPF da equipe (login e busca no "Convidar membros" do grupo, por isso continua até para secretária); data de nascimento só do médico (paciente de teste do WhatsApp); paciente: nome, CPF, nascimento (identificação no WhatsApp) e telefone. A Política de Privacidade foi atualizada com essas finalidades.
- **Observações do paciente:** ficam, com aviso na tela para não registrar diagnósticos ou outros dados de saúde.
- **Banco (`migrar_banco.py`):** fase 1, que roda neste deploy: `UPDATE ... SET NULL` em todos esses campos (e no e-mail das contas `usuarios` de tipo paciente). As colunas ainda existem porque a versão anterior do app, que atende durante o deploy, lê essas colunas em toda página; derrubar já daria erro 500 nesse intervalo. **Fase 2 (PENDENTE, num deploy seguinte):** trocar os UPDATE e os `ADD COLUMN` antigos dessas colunas por `ALTER TABLE ... DROP COLUMN IF EXISTS`.
- Validado num PostgreSQL de verdade: banco criado com o código antigo e dados preenchidos -> migração nova -> 0 registros com esses dados, e-mail da equipe intacto, idempotente (2ª execução ok), app novo e app antigo funcionando no banco migrado.
- Removidos: `cep_incompleto` (models), `_preencher_endereco_emergencia` (routes_medico), JS de CEP/contato de emergência nas telas, `test_autocadastro_paciente_endereco.py`. Novo: `test_lgpd_minimizacao.py` (22 checks). Ajustados: test_smoke, test_meus_dados, test_meus_dados_paciente, test_paciente_da_empresa, test_grupo_agendamento, test_cadastro_global_importar_cpf, seed.py (pacientes sem e-mail). Suíte 82/82.
- Atenção: os backups automáticos do Render ainda guardam esses dados até expirarem pelo prazo de retenção do plano.
- **Acompanhante (2026-10-21, pedido do Silvan):** saíram o nome e o telefone do acompanhante do "Novo agendamento" (dado de terceiro, sem uso) e a caixa "Precisa de acompanhante" do modelo de preparo e do cadastro de exame (só servia para exigir esse preenchimento). `Agendamento.acompanhante_nome/telefone` saíram do modelo e `migrar_banco.py` apaga os valores (fase 1, mesmo esquema). `Exame.precisa_acompanhante` fica no modelo SEM USO, porque a coluna é NOT NULL e, num banco criado pelo `db.create_all()`, não tem valor padrão no banco. As perguntas sobre acompanhante do FAQ do MedIA continuam (são orientação ao paciente). Fase 2 inclui `agendamentos.acompanhante_nome/telefone`.
- Criar conta: saiu também o aviso "Depois de criar sua conta, você cadastra seu(s) local(is) de atendimento em 'Meus Locais de Atendimento'". Ele ficava logo abaixo do endereço e apontava para um menu que já não existe (virou "Grupos de trabalho").

## Anúncio do dono como popup (2026-10-20, pedido do Silvan)

- Em Dono > Anúncios, novo interruptor **"Abrir como popup"**. Desmarcado: o aviso fica só no sino, como antes. Marcado: além do sino, abre numa janela na tela que a pessoa abrir e só fecha pelo **"Entendi"**, que marca como lido. Clicar fora ou apertar Esc não fecha. Enquanto não clicar, a janela abre de novo a cada tela.
- Vale para todos os destinatários do anúncio (médico e secretária, ou "todo mundo").
- Vários anúncios de popup pendentes aparecem juntos numa janela só ("Avisos do MedIA"), com até 5 por vez. Não abre junto com o popup de boas-vindas do cadastro: aparece na tela seguinte.
- Código: `Notificacao.popup` (models, `migrar_banco.py` ADD COLUMN), `dono.anuncio_enviar`, `dono/anuncios.html`, `injetar_notificacoes` (app/__init__.py, `notificacoes_popup`), modal `#modalAnuncios` em base.html, rota `medico.notificacoes_popup_entendi`. Essa rota fica sem `@staff_required` de propósito: quem tem 2+ grupos vê o popup ainda na tela de escolher o grupo, e o staff_required mandaria o "Entendi" de volta para essa escolha sem marcar nada.
- Teste: `test_anuncio_popup.py` (19 checks). Conferido no navegador: abre ao entrar, clicar fora não fecha, "Entendi" fecha e não volta. Suíte 83/83.

## Criar conta: primeiro escolher como entrar (2026-10-20, pedido do Silvan)

- `/cadastro` agora começa por `auth/cadastro_escolher.html`, que pergunta "Como você quer entrar no MedIA?" e mostra **Continuar com Google** e **E-mail e senha**. O formulário só abre depois: pela volta do Google (sessão `google_cadastro`) ou em `/cadastro?metodo=senha`.
- Pensado para crescer: uma forma nova de entrar (Microsoft, Apple...) é mais um botão nessa tela e um retorno para `auth.cadastro`, como o Google já faz.
- Sem Google configurado (sem GOOGLE_CLIENT_ID/SECRET), não há o que escolher e o formulário abre direto. POST de `/cadastro` não mudou.
- No formulário saiu o botão do Google. No modo e-mail e senha aparece "Escolher outra forma de entrar"; no modo Google, "Cadastrar sem o Google" leva a `?metodo=senha`. No login, o link virou só "Ainda não tem conta? Crie sua conta", que leva à escolha.
- Junto: no cadastro pelo Google o campo se chama só "CPF" (não "será seu login"), porque a conta nasce sem senha e o login por CPF exige senha.
- Teste: `test_login_google.py` (escolha, formulário por e-mail e senha, rótulo do CPF). Suíte 83/83. Conferido no navegador (computador e celular, sem rolagem lateral).

## Grupo: editar dados e criar outro + permissões (2026-10-20, pedido do Silvan)

- Quem tem um grupo só cai direto em "Convidar membros" (atalho de `grupo.meus_grupos`) e não tinha como editar o grupo nem criar outro: o link "Meus grupos" voltava para a mesma tela. Agora:
  - "Convidar membros" ganhou **"Dados do grupo"** (Dados Cadastrais, `medico.clinica_configuracoes`, só para o grupo ativo e para quem tem `perm_dados_clinica`) e **"Criar outro grupo"**;
  - o link "Meus grupos" usa `?lista=1` e mostra a lista (com "Criar novo grupo"); a lista também ganhou "Dados do grupo" no grupo ativo.
- **ATUALIZAÇÃO (mesmo dia, pedido do Silvan):** o menu "Grupos de trabalho" passou a abrir SEMPRE a lista "Meus grupos", mesmo com um grupo só (o atalho para "Convidar membros" e o `?lista=1` saíram; os botões em "Convidar membros" também). A lista é o centro: "Criar novo grupo", "Ver membros / Convidar" e "Dados do grupo".
- **"Dados do grupo"** (`medico.clinica_configuracoes`, antes "Dados Cadastrais") ficou só com o **nome do grupo**. Razão social, CNPJ, telefone, e-mail de contato e endereço saíram, porque nada no sistema usava esses dados (as colunas do `grupos` continuam no banco, sem uso). Salvar volta para "Meus grupos". Também saiu o link para **Dados Fiscais** (NFS-e): a tela só guardava configuração, sem nenhuma emissão de nota; a rota continua existindo por URL. Com isso, a trava de endereço por CEP dessa tela também deixou de existir (`test_clinica_config_cep_nao_bloqueia.py` removido).
- Tela de permissões: saiu **"Gerenciar filiais"**, porque filiais deixaram de existir e `perm_filiais` não controlava nada (a coluna fica no banco, sem uso). **"Editar dados da clínica"** virou **"Editar dados do grupo"**: continua controlando quem abre "Dados do grupo" (e Dados Fiscais por URL). O texto "em todas as filiais" virou "em todos os grupos".
- Testes: `test_grupo_editar_criar.py`; ajustados test_smoke, test_dados_cadastrais_fecha_ao_salvar, test_dados_fiscais_menu, test_menu_cadastro_geral_unificado. Suíte 83/83.

## Excluir grupo de trabalho (2026-10-21, pedido do Silvan - opção 1: só grupo vazio)

- Em "Meus grupos", o **dono** do grupo tem o botão **"Excluir"** (com confirmação). A rota é `grupo.excluir` (POST `/grupos/<id>/excluir`).
- Só exclui grupo **vazio**. Se tiver outras pessoas ativas, pacientes, agendamentos, exames, modelos de preparo, itens de FAQ ou perguntas de paciente, nada é apagado e a mensagem lista o que ainda existe (`_o_que_impede_excluir`, que cobre toda tabela com `grupo_id`).
- Não conta: o próprio médico como paciente. `routes_medico._paciente_teste_do_medico` cria esse cadastro (com o CPF dele) e ele entra sozinho em todo grupo que o médico cria; sem essa exceção, nenhum grupo seria "vazio". Na exclusão sai só o vínculo; o cadastro dele continua.
- Vão junto com o grupo: convites, vínculos de membro (do dono e de quem já saiu) e o vínculo do próprio médico como paciente. Se era o grupo ativo, a sessão deixa de apontar para ele.
- Administrador que não é dono não exclui. A exclusão completa (grupo com dados) não foi feita: as opções 2 e 3 ficaram de fora.
- Atenção: se o médico usou "Testar IA" dentro do grupo, o agendamento e o exame de teste fazem o grupo deixar de ser vazio.
- Teste: `test_grupo_excluir.py` (11 checks).

## Especialidade obrigatória no modelo de preparo (2026-10-21, relatado pelo Silvan)

- O médico conseguia salvar "Novo modelo de preparo" (e editar) sem informar "Sua especialidade". Desde 2026-10-19 ela não é pedida no cadastro e é nesse formulário que o médico a informa, então passou a ser **obrigatória**: `required` no select e checagem no servidor (`_falta_especialidade_do_medico` em routes_medico, em `preparo_modelos_novo` e `preparo_modelos_editar`). Vazia ou fora da lista: "Informe a sua especialidade." e nada é salvo.
- Só vale para médico e quando o campo aparece na tela (secretária não tem o campo).
- Sobre a caixa "Mostrar exames de todas as especialidades": ela tira o filtro da lista "Tipo de exame" pela especialidade escolhida. Sem especialidade, não fazia nada; agora, com a especialidade obrigatória, sempre tem efeito.
- Teste: `test_tipo_exame_nao_encontrado.py` (especialidade vazia e inventada recusadas).

## WhatsApp: data de nascimento com ou sem "/" (2026-10-21, pedido do Silvan)

- `whatsapp_conversa._extrair_data_nascimento` passou a aceitar, além de 16/11/1983 e 16-11-1983: os 8 números juntos (**16111983**), ponto (16.11.1983) e espaço (16 11 1983). Data inexistente (31/02/1990), ano com 2 dígitos e ordem ano-mês-dia continuam recusados.
- Mensagens que pedem a data agora dizem "assim: 01/01/1990 (ou só os números: 01011990)".
- Teste: `test_whatsapp_identificacao.py` (formatos aceitos e recusados, e a identificação completa com "12041985").

## Telas em janela (popup) e tela única de exames agendados (2026-10-21, pedidos do Silvan)

- **Telefone com máscara:** filtro Jinja `telefone` (app/__init__.py) mostra (27) 99999-9999 na lista, no detalhe, nas solicitações e no relatório de pacientes. "Telefone (login)" virou "Telefone": o login do paciente é CPF + nascimento.
- **Pacientes (lista):**
  - **"Editar"** abre uma janela e volta para a lista (`origem=lista` em `pacientes_editar`). O "Editar cadastro" saiu do detalhe. Na janela dá para editar nome, **CPF, telefone** (liberados a pedido do Silvan) e observações; a data de nascimento continua fixa. O cadastro do paciente é da plataforma inteira, então: CPF novo precisa ser válido e não pode ser de outro paciente; telefone novo vai também para a conta de acesso (`usuario.telefone` e os outros cadastros dela, como em `paciente.meus_dados`). Se o CPF não mudou, não é conferido, porque há cadastros antigos com CPF que não passa na conferência. Com erro, a lista volta com a janela de edição aberta (`session["editar_paciente_form"]`).
  - **"Detalhes"** virou **"Todos os agendamentos"**: janela que carrega `medico.pacientes_agendamentos` (pedaço de HTML `_paciente_agendamentos.html`), com passados e futuros, médico e situação (Próximo/Passado), **só do grupo atual**. O detalhe antigo listava `paciente.agendamentos` de qualquer clínica. Médico sem perm_pacientes vê só os dele.
  - **"Novo paciente"** numa janela em duas etapas. 1) CPF: `medico.pacientes_buscar_cpf` (JSON: invalido / ja_e_paciente / importar / novo); se já tem cadastro no MedIA, botão "Importar para este grupo" (POST `pacientes_importar`). 2) Nome, telefone e nascimento. Erro: `_voltar_com_erro` guarda os campos em `session["novo_paciente_form"]` e volta para `/equipe/pacientes?novo=1` com a janela aberta e o motivo dentro dela. O cadastro pela equipe passou a conferir o CPF (`validar_cpf`); vários testes usavam CPFs inventados e foram trocados por válidos.
- **Exames agendados (tela única, `medico.medico_agenda_pessoal`):** o item de menu "Agendar exame" saiu e virou botão com janela nessa tela (POST em `agenda_novo` com `origem=agenda`; erro volta com `?agendar=1`, `session["agendar_form"]`). Ganhou a coluna **Médico**. **Médico vê só os dele** (mesmo com perm_equipe, a pedido do Silvan); **secretária vê os de todos os médicos do grupo**, com filtro opcional por médico. No menu: "Meus exames agendados" (médico) ou "Exames agendados" (secretária). Na janela, o select de médico mostra só quem atende o exame escolhido (`data-medicos`) e escolhe sozinho quando há um só. Links "Novo agendamento" do painel, dos primeiros passos e do detalhe do paciente apontam para `?agendar=1`. A rota `agenda_novo` (página inteira) continua existindo.
- **Meu FAQ:** "Adicionar manualmente" abre uma janela (POST em `faq_novo` com `origem=lista`; erro volta com `?novo=1`, `session["faq_novo_form"]`). Função nova `_exames_para_faq`.
- Testes novos: `test_exames_agendados_tela_unica.py`, `test_faq_adicionar_janela.py`; `test_paciente_da_empresa.py` cobre máscara, editar, agendamentos e novo paciente em janela. Suíte 86/86. Conferido no navegador: janela de agendar com o filtro de médico.

## Meus grupos: "Dados do grupo" e "Ver membros / Convidar" em janela (2026-10-21, pedido do Silvan)

- "Dados do grupo": janela com o nome, POST em `medico.clinica_configuracoes` (que já volta para "Meus grupos").
- "Ver membros / Convidar": janela com um iframe da própria tela `grupo.convidar`, para não reescrever a busca por CPF, criar conta, permissões e remover. **Mecanismo novo em base.html:** um script no `<head>` marca `<html class="embutido">` quando a página está dentro de um iframe, e o CSS esconde menu lateral, topo, avisos de instalar e de notificações e tudo com a classe `so-fora-da-janela` (o caminho "Meus grupos > ..." do convidar). O popup de anúncios não abre dentro da janela. Ao fechar, se algo mudou lá dentro, a lista recarrega para atualizar a contagem. Serve para outras telas que precisem abrir em janela.

## Meus grupos: "Selecionar" não trocava o grupo (2026-10-21, relatado pelo Silvan)

- A lista "Meus grupos" usava uma marca própria de grupo ativo (`session["grupo_ativo_id"]`) que nada mais lia; o grupo de verdade (topo e todas as telas) é `clinica_utils.empresa_atual()` (`session["empresa_id"]`). Resultado: o topo dizia um grupo, a lista mostrava "Selecionar" nele, e clicar em "Selecionar" não trocava nada.
- Agora `routes_grupo._grupo_ativo_id()` lê `empresa_atual()` e `grupo.selecionar` chama `selecionar_clinica()` (que grava `empresa_id`). "Sair do grupo" limpa as duas chaves. Teste em `test_grupo_editar_criar.py`.
- Para que serve: quem participa de mais de um grupo escolhe com qual está trabalhando (pacientes, exames, agenda e perguntas mostrados são os do grupo selecionado). Com um grupo só, ele já vem selecionado.

## Médicos por preparo (2026-10-21, pedido do Silvan)

- Um mesmo exame, com o mesmo preparo, pode ser feito por mais de um médico. Item de menu novo **"Médicos por preparo"** (`medico.preparos_medicos`, logo abaixo de "Exames & preparo"): lista cada preparo com seus exames e médicos (principal em azul, associados em cinza); o botão "Médicos" abre uma janela com caixas de seleção (o principal fica marcado e travado). Salvar (`preparos_medicos_salvar`) grava os associados em `Exame.medicos_extra` de TODOS os exames que usam aquele preparo.
- Reaproveita o que já existia: agenda, perguntas e listas do médico já usavam `medicos_extra` (`Exame.medico_pode_atender`).
- **Regra nova de edição:** `PreparoModelo.pode_ser_editado_por` e `Exame.pode_ser_editado_por` passaram a aceitar também os médicos associados (antes, só quem criou). As listas do médico (Exames & preparo, exames, dropdowns de modelo) usam essa regra, então o associado passa a ver e editar o preparo. Saiu a trava antiga que impedia associar médicos a um exame com dono. Mensagens "Só fulano pode editar" viraram "Só fulano e os médicos associados podem editar".
- Quem associa: secretária (qualquer preparo do grupo) e médico só nos preparos que ele pode editar. Conta sem grupo: aviso para criar um grupo e convidar colegas.
- Teste: `test_medicos_por_preparo.py` (13 checks); `test_dono_conteudo_clinico.py` ajustado às mensagens novas.

## Exames agendados em calendário (2026-10-21, pedido do Silvan)

- A tabela de `medico/medico_agenda_pessoal.html` virou um calendário com **FullCalendar 6.1.15** (jsdelivr: `fullcalendar@6.1.15/index.global.min.js` e a tradução `@fullcalendar/core@6.1.15/locales/pt-br.global.min.js`). Visões: Mês, Semana, Dia e Lista; no celular abre na Lista da semana, com os botões embaixo.
- Uma cor por médico (`medico_id % 8`); encerrado aparece apagado. A duração do exame (`Exame.duracao_minutos`), quando existe, define o fim do evento.
- Clicar num exame abre a janela `#modalAgendamento` (paciente, exame, médico, Atendimento, Resultado e Encerrar, que estavam na tabela). Clicar num dia ou horário vazio abre "Agendar exame" com a data preenchida (no mês, às 08:00).
- Os eventos são gerados no próprio template (`var eventos = [...]`); a rota passa `timedelta` para calcular o fim. Filtro por médico e regras de quem vê o quê não mudaram.
- Testes ajustados: `test_exames_agendados_tela_unica.py` (lê os eventos) e `test_atendimento_encerrar_rapido.py`. Conferido no navegador (computador e celular).

## Agendamento: conflito de horário do mesmo médico (2026-10-21, relatado pelo Silvan)

- Dava para marcar dois exames do mesmo médico no mesmo dia e hora. `agenda_novo` agora chama `_agendamento_em_conflito(medico_id, inicio, duracao)`: cada exame ocupa da hora marcada até hora + `Exame.duracao_minutos` (sem duração cadastrada, só a hora exata). Se sobrepõe outro agendamento do MESMO médico (em qualquer grupo, porque é a agenda da pessoa), recusa com "Fulano já tem um exame nesse horário: <exame> com <paciente>, em dd/mm/aaaa às hh:mm" e a janela reabre com os dados. Outro médico no mesmo horário é aceito.
- Teste em `test_exames_agendados_tela_unica.py` (mesmo horário, dentro da duração, terminando depois do início do outro, logo após o fim, outro médico).

## Calendário: remarcar e cancelar exame (2026-10-21, pedido do Silvan)

- Na janela de detalhes do exame (calendário de exames agendados): "Remarcar para" (data e hora) e "Cancelar exame" (com confirmação). Somem quando o atendimento já foi encerrado.
- `medico.agenda_remarcar` (POST data_hora): mesma checagem de conflito do agendar (`_agendamento_em_conflito`, que ganhou `ignorar_id` para não conflitar com ele mesmo).
- `medico.agenda_cancelar`: apaga o agendamento. Não cancela se encerrado ou com resultado anexado. Conversas do paciente (ChatMensagem, ConversaWhatsapp) ficam, só perdem o vínculo (`agendamento_id = NULL`).
- Regra de acesso igual ao "Encerrar" (`_agendamento_do_escopo_ou_404`): grupo atual; médico só os dele.
- O paciente NÃO é avisado pelo WhatsApp da remarcação nem do cancelamento (só existe aviso na criação).
- Teste em `test_exames_agendados_tela_unica.py`.

## Menu "Agenda de Exames" (2026-10-21, pedido do Silvan)

- O item do menu lateral "Meus exames agendados" (médico) / "Exames agendados" (secretária e demais) passou a se chamar **"Agenda de Exames"** para todos. O título da tela (`medico/medico_agenda_pessoal.html`) também; o subtítulo continua dizendo se são os exames do médico ou os de todos os médicos do grupo.
- Testes ajustados: `test_exames_agendados_tela_unica.py`, `test_menu_cadastro_geral_unificado.py` (ordem do menu).

## Remarcar: aviso dentro da janela e conflito pela duração explicado (2026-10-21, pedido do Silvan)

- Remarcar com erro (horário ocupado ou data inválida) não fecha mais a janela com o aviso no topo: `agenda_remarcar` guarda `session["remarcar_erro"]` (id, mensagem, data tentada) e volta com `?remarcar=<id>`; a tela reabre a janela desse exame (vai para o mês dele) com o aviso dentro (`#ag_erro`) e a data tentada no campo. `abrirDetalhes()` no JS é a mesma função do clique no exame.
- Mensagem de conflito (`_mensagem_conflito`, usada no agendar e no remarcar): mesmo horário continua "já tem um exame nesse horário"; sobreposição pela duração diz "Não é possível marcar ... por causa da duração dos exames", mostra a duração e a previsão de término do outro exame e a deste, e sugere o horário ("a partir das HH:MM" ou "até as HH:MM ou a partir das HH:MM").
- Teste: `test_exames_agendados_tela_unica.py`. Conferido no navegador (Playwright).

## Permissão "Associar médicos aos exames" (2026-10-21, pedido do Silvan)

- Nova permissão `Usuario.perm_medicos_preparo`, na tela de permissões da equipe: "Associar médicos aos exames (Médicos por preparo)". Sem ela, o menu "Médicos por preparo" some e as rotas `preparos_medicos`/`preparos_medicos_salvar` mandam de volta (`permissao_required`). Médico com ela continua só nos preparos que pode editar (`_pode_associar_medicos`).
- Padrão: quem cria a conta (`conceder_todas_permissoes`) e secretária (`definir_permissoes_padrao`) têm; médico convidado não tem.
- Migração (`migrar_banco.py`, em Python, logo depois do bloco SQL): só quando a coluna ainda não existe, cria a coluna e liga a permissão para TODOS os médicos e secretárias existentes (para ninguém perder o que já usava). Roda uma vez só - rodar de novo não desfaz quem tirou a permissão de alguém. INSERT do dono atualizado. Validado em PostgreSQL a partir do banco da versão anterior, duas vezes.
- Teste: `test_medicos_por_preparo.py`.

## WhatsApp: conversa presa em "Não encontramos nenhum exame em preparo" (2026-10-21, relatado pelo Silvan)

- Causa: o paciente identificado (CPF + nascimento) sem nenhum agendamento ativo ficava com `conversa.paciente_id` preenchido; toda mensagem seguinte ("ok", "sair", outro CPF) caía no ramo "já identificado, falta escolher o exame" e repetia `MENSAGEM_SEM_EXAME_ATIVO` até a sessão expirar.
- Correção (`app/whatsapp_conversa.py`): nova `_sem_exame_ativo(conversa)` desfaz a identificação (paciente, exame em foco e CPF pendente) - usada na identificação e quando o exame em foco some depois (encerrado/cancelado). A mensagem ganhou "Para consultar com outro CPF, é só enviar o CPF." A próxima mensagem recomeça pelo CPF. Não conta como tentativa de identificação errada.
- Teste novo: `test_whatsapp_sem_exame_ativo.py`.

## Modelos de preparo: coluna "Médico Criador" (2026-10-21, pedido do Silvan)

- Na lista de modelos de preparo (`medico/preparo_modelos_lista.html`), a coluna "Médico" passou a se chamar "Médico Criador" (é o médico principal do exame; os associados ficam em "Médicos por preparo").

## Linha do tempo do preparo agrupada por dia (2026-10-21, pedido do Silvan)

- Página pública do preparo (`paciente/preparo_publico.html`) e PDF: a data aparece uma vez, com os itens do dia embaixo (antes repetia a mesma data em cada item). Quando há horário, ele aparece como "às HH:MM" uma vez antes dos itens daquele horário. O detalhe que só repetia a data (alimentos) some.
- `app.preparo_publico.agrupar_por_dia()` monta `linha_do_tempo_por_dia` (a `linha_do_tempo` plana continua no documento). No PDF, uma linha da tabela por dia, com os itens em lista.
- Teste: `test_preparo_publico.py`. Conferido no navegador.

## Resposta pronta de alimento: "carro" casava com "claro" (2026-10-21, relatado pelo Silvan)

- "Posso ir de carro?" recebeu o rascunho "Sim, Líquidos claros está entre os alimentos sugeridos...": a tolerância a erro de digitação (`faq_engine._palavras_correspondem`, SequenceMatcher >= 0.8) aceitou "carro" ~ "claro" (0.8), e 1 de 2 palavras do nome já atinge o limiar de 0.5. Como a resposta pronta de alimento vem antes das IAs no fluxo (validador -> FAQ exata -> alimento/medicamento por regras -> IAs de resposta), as IAs nem foram chamadas.
- Correção: além do ratio, a palavra curta (até 6 letras) só aceita 1 letra de diferença (distância de edição); longas, até 2. "amendoin", "chocolatte" etc. continuam reconhecidos.
- Teste novo: `test_alimento_palavra_parecida.py`.

## Resposta pronta de alimento/medicamento removida: fora da FAQ, sempre as 2 IAs (2026-10-21, decisão do Silvan)

- Regra do Silvan: toda pergunta deve passar pelas 2 IAs. A etapa "resposta pronta de alimento/medicamento" (comparação de palavras com o preparo, `faq_engine.buscar_resposta_alimento/buscar_resposta_medicamento`) vinha antes das IAs e as pulava quando casava - e errava ("carro" -> "Líquidos claros", "nimesulida" -> Clopidogrel). As IAs já recebem o preparo completo (alimentos, prazos, medicamentos).
- Fluxo novo, igual no WhatsApp (`whatsapp_conversa._responder_pergunta`), no chat do paciente (`routes_paciente.chat`) e no Testar IA (`routes_medico.testar_ia`): IA validadora -> FAQ (pergunta IDÊNTICA já aprovada) -> 2 IAs. Regras de aprovação sem mudança.
- Código removido de `app/faq_engine.py`: as duas funções, a tabela de categorias de alimento e os limiares delas. `_palavras_correspondem` (com a correção carro/claro) fica - é usada pela FAQ do MedIA (`base_conhecimento`). Telas: `chat.html`/`perguntas.html` continuam reconhecendo as origens antigas (`alimento_aguard` etc.) para o histórico; `testar_ia.html` limpou os textos de origem alimento/medicamento.
- Custo: perguntas simples de alimento ("posso comer amendoim?") agora chamam as IAs.
- Testes ajustados: `test_whatsapp_pergunta.py`, `test_aprovacao_configuravel.py` (IA simulada), `test_smoke.py`, `test_medicamento_nao_cadastrado_revisao.py`, `test_alimento_palavra_parecida.py`.

## FAQ grava e procura a pergunta com a digitação corrigida (2026-10-21, pedido do Silvan)

- Problema: "Posso ir de carrp?" foi aprovada e entrou no FAQ com o erro; depois "POsso ir de carro?" não achava a resposta (o FAQ só responde pergunta idêntica) e ia de novo para as IAs.
- A IA validadora (`ia_preparo.validar_pergunta`, já chamada em toda pergunta do WhatsApp, sem custo de chamada extra) agora, quando VALIDA, devolve numa 2ª linha "PERGUNTA: ..." a mensagem só com ortografia/digitação/acentos corrigidos. `_extrair_pergunta_corrigida` descarta a correção se o tamanho mudar demais (ex.: IA completou com o histórico). Resultado em `pergunta_corrigida` (None = sem correção). max_tokens do validador 12 -> 200.
- WhatsApp (`_responder_pergunta`): procura o FAQ pela versão corrigida e grava em `PerguntaPendente.pergunta_faq` (coluna nova, migração ADD COLUMN IF NOT EXISTS). Ao aprovar (manual em `perguntas_responder` ou automática em `aprovar_pergunta_automaticamente`), o FAQ recebe `pergunta_faq or pergunta`. O médico vê e o paciente recebe citado o texto original. Decisão do Silvan: sem campo de edição na janela de aprovação - se a correção sair errada, ajustar em Meu FAQ > Editar.
- O chat web do paciente não passa pelo validador (já era assim): lá continua o texto original.
- FAQ antigo com erro (ex.: "Posso ir de carrp?" no media-dev): corrigir em Meu FAQ > Editar.
- Teste novo: `test_faq_pergunta_corrigida.py`.

## Pergunta corrigida vai para as IAs e para o paciente; tela mostra as 2 IAs sempre (2026-10-21, pedido do Silvan)

- WhatsApp: `responder_com_ia` recebe a pergunta já corrigida pela IA validadora (evita a IA interpretar errado "caro" em vez de "carro"). Ao aprovar, a mensagem ao paciente cita a versão corrigida ("Sobre sua pergunta \"Posso ir de carro?\""), também nas variáveis do template da Meta.
- Portal de atendimento (janela da pergunta) e Perguntas pendentes: abaixo de "Pergunta", "Pergunta corrigida pela IA" quando difere do original.
- As IAs escolhidas aparecem sempre na janela: a que respondeu com a sugestão; a que não respondeu com o motivo - "não soube responder com base no preparo cadastrado" (marcador NAO_SEI / recusa disfarçada), "deu erro" ou "não está configurada (sem chave de API)". `_responder_com_duas_ias` devolve `situacao` {nome: respondeu|nao_sabe|erro|nao_configurada} (inclui a reserva, se entrou); gravado em `PerguntaPendente.ias_situacao` (coluna nova, "Claude=respondeu;ChatGPT=nao_sabe") via `formatar_situacao_ias`; lido por `PerguntaPendente.situacao_ias`. Perguntas antigas (sem a coluna preenchida) continuam com a tela de antes.
- Teste: `test_faq_pergunta_corrigida.py` (estendido).

## Apagar pergunta sem responder (2026-10-21, pedido do Silvan)

- Nova rota `medico.perguntas_excluir` (POST `/equipe/perguntas/<id>/excluir`): apaga uma PerguntaPendente ainda não respondida (pendente ou aguardando aprovação) - o paciente não recebe resposta e nada vai para o FAQ. Mesma regra de quem pode responder (médico só nos exames que atende; gerais com perm_pacientes). Já respondida: 404 (essas se apagam em Últimas respondidas). O histórico de conversa (ChatMensagem) fica.
- Botão "Apagar pergunta" (com confirmação) na janela da pergunta do Portal de atendimento e em Perguntas pendentes.
- Teste: `test_faq_pergunta_corrigida.py` (bloco no fim).

## Botão "Usar" nas sugestões (2026-10-21, pedido do Silvan)

- Portal de atendimento (janela da pergunta) e Perguntas pendentes: cada sugestão (Claude, ChatGPT, Gemini, FAQ do MedIA) tem o botão "Usar", que copia o texto dela para o "Rascunho final" da mesma pergunta; o médico ainda pode editar antes de aprovar. Macro `sugestao` em `portal/atendimento.html`; script no fim das duas telas (classe `usar-sugestao`, texto em `data-texto`). Conferido no navegador (inclusive texto com aspas e <>).

## IAs respondem com conhecimento geral quando o preparo não cobre a dúvida (2026-10-21, pedido do Silvan)

- Antes: "Que horas tenho que chegar na clínica?" -> as 2 IAs devolviam NAO_SEI, porque o PROMPT_SISTEMA manda responder SÓ com o preparo e o preparo não fala do horário.
- Agora: nova regra no PROMPT_SISTEMA para dúvida prática sobre o exame/atendimento (horário de chegada, duração, o que levar, acompanhante, dirigir, recuperação) sem informação no preparo: a IA começa com `MARCADOR_CONHECIMENTO_GERAL` ("CONHECIMENTO_GERAL_REVISAR") e responde com o que em geral se pratica, dito como orientação geral. Nunca para diagnóstico, resultado, tratamento; medicamento continua com a regra própria. NAO_SEI fica para o resto.
- Mesmo tratamento do marcador de medicamento não cadastrado (`_extrair_marcador_medicamento_nao_cadastrado` aceita os dois): sinal `exige_revisao_medicamento` -> SEMPRE vai para o médico, mesmo com aprovação automática desligada. Resposta com o marcador não é descartada como "recusa disfarçada".
- `situacao` da IA: "respondeu_geral". Tela (portal e Perguntas pendentes): aviso "Resposta com conhecimento geral da IA - não está no preparo cadastrado" e rótulo "Sugestão do Claude (conhecimento geral)" (`PerguntaPendente.usou_conhecimento_geral`). Vale também para a resposta de medicamento não cadastrado (também é conhecimento geral).
- Custo: nenhuma chamada a mais (mesma chamada, outra instrução). Depois de aprovada, entra no FAQ do médico e responde direto da próxima vez.
- Teste novo: `test_ia_conhecimento_geral.py`.

## Validador: "Que horas tenho que chegar na clínica?" bloqueada como fora do exame (2026-10-21, relatado pelo Silvan)

- Sintoma no WhatsApp: "Que horas tenho que chegar na clinica?" e "Posso ir de caro/" receberam "Este chat é só para dúvidas sobre o preparo" (classificação fora_do_exame), embora o prompt diga que assuntos da clínica são VALIDA - e a mesma pergunta tinha passado minutos antes.
- Causa provável (sem chave de IA aqui para reproduzir com a IA real): desde que o validador passou a devolver também a pergunta corrigida, o limite subiu de 12 para 200 tokens; com espaço, a IA às vezes explica a classificação (ex.: "Não se encaixa em FORA_DO_EXAME_ENCAMINHAR..."), e a leitura antiga procurava o marcador em qualquer ponto da 1ª linha.
- Correção (`ia_preparo.validar_pergunta`): a categoria é a primeira linha que COMEÇA com um marcador (ignorando *, aspas, ponto); prompt reforça "1ª linha só a categoria, nunca explique" e cita "que horas chegar" e "ir de carro/acompanhante" como assuntos da clínica (VALIDA); limite 200 -> 120 tokens.
- Teste: `test_ia_validador_pergunta.py` (casos com explicação antes/depois).

## Validador: "fora do exame" não bloqueia mais sozinho (2026-10-21, relatado pelo Silvan)

- Mesmo depois da leitura estrita da categoria, a validadora continuou classificando "Que horas tenho que chegar na clinica?" e "Posso ir de caro/" como fora do exame (no WhatsApp real). Causa exata não confirmada (sem chave de IA aqui).
- Mudança (`whatsapp_conversa._responder_pergunta`): `fora_do_exame` da validadora vira só um indício - a pergunta segue para FAQ e as 2 IAs; o aviso "Este chat é só para dúvidas sobre o preparo" só sai se as IAs também não tiverem resposta (final None), sem criar pendente. `sem_sentido` continua encerrando direto. Custo: mensagens realmente fora do assunto passam a gastar as 2 chamadas das IAs (raras).
- Log novo (`ia_preparo.validar_pergunta`, nível INFO): quando a validadora diz sem_sentido/fora_do_exame, registra provedor, pergunta e a resposta crua dela - ver nos logs do Render ("Validador (...) classificou como ...") para entender a causa.
- Teste: `test_ia_conhecimento_geral.py` (2 casos novos).

## Validador: exemplos no prompt (2026-10-21)

- O log do Render mostrou a causa: a validadora em uso é o **ChatGPT (gpt-4o-mini)** e ela responde literalmente `FORA_DO_EXAME_ENCAMINHAR` para "Que horas tenho que chegar na clinica?" - é julgamento do modelo (pequeno), não leitura errada. `PROMPT_SISTEMA_VALIDADOR` ganhou exemplos explícitos (chegar na clínica, ir de carro, duração, documento, endereço, café -> VALIDA; jogo, chuva -> FORA; teclado -> SEM_SENTIDO) e a frase "FORA só quando for evidente que não tem nada a ver com saúde, exame, clínica ou atendimento". A rede de segurança anterior (fora do exame confirmado pelas 2 IAs) continua. Alternativa, se ainda errar: trocar a IA validadora para Claude em Painel do dono > Configurações.

## Dados do paciente nas respostas via marcadores; FAQ fica genérico (2026-10-21, pedido do Silvan)

- Problema: a resposta aprovada "No seu caso, o exame está marcado para 29/10/2026 às 11:40" entraria no FAQ e seria reenviada a outros pacientes. E bug encontrado junto: `ia_preparo._formatar_contexto_preparo` mandava às IAs a data do agendamento mais recente do TIPO de exame (de qualquer paciente), com todos os prazos calculados a partir dela.
- Novo `app/marcadores_resposta.py`: marcadores `{data_exame}`, `{hora_exame}`, `{N dias antes}`, `{N horas antes}`; `preencher_marcadores(texto, agendamento)` (mesmas contas dos prazos do preparo; sem agendamento vira texto genérico, ex. "3 dias antes do exame"); `agendamento_do_paciente(paciente_id, exame_id)` (o em aberto mais recente, senão o mais recente); `resposta_para_paciente`.
- IAs: o contexto não leva mais nenhuma data (só prazos relativos); o PROMPT_SISTEMA proíbe data/horário concreto do paciente e nome, e ensina os marcadores.
- O FAQ e `PerguntaPendente.resposta` guardam o texto COM marcadores. Preenchidos na entrega: FAQ e aprovação automática no WhatsApp (`_responder_pergunta`, com o agendamento em foco) e no chat web (`routes_paciente.chat`); Testar IA; mensagem do WhatsApp ao aprovar (`perguntas_responder` usa `pergunta.resposta_para_paciente`); histórico da área do paciente (`chat.html` usa `resposta_para_paciente`). `ChatMensagem.resposta` grava o texto já preenchido (o que o paciente viu).
- Janela de aprovação (portal e Perguntas pendentes): lembrete dos marcadores embaixo do rascunho e prévia ao vivo "Como o paciente vai receber" (JS com a mesma conta; data do exame em `data-agendamento`, de `PerguntaPendente.agendamento_iso`). Só aparece quando há marcador. Conferido no navegador.
- Teste novo: `test_marcadores_resposta.py` (inclui 2 pacientes com horários diferentes recebendo a mesma resposta do FAQ, cada um com o seu).

## Médico não vê marcador: aprova o texto com as datas do paciente (2026-10-21, pedido do Silvan)

- Feedback: mostrar {hora_exame} no rascunho "induz muito ao erro do médico". Agora a janela de aprovação (portal e Perguntas pendentes) mostra sugestões e rascunho já preenchidos com as datas do paciente (`PerguntaPendente.para_paciente(texto)`; `situacao_ias` já devolve preenchido); o botão "Usar" copia o texto preenchido. Saíram o lembrete dos marcadores e a prévia ao vivo; ficou a nota "As datas deste paciente (29/10/2026, 11:40) são ajustadas automaticamente para cada paciente quando a resposta for reutilizada" (`datas_do_paciente`).
- Ao aprovar (`perguntas_responder`) e ao editar em Últimas respondidas: `marcadores_resposta.generalizar_datas(texto, agendamento)` troca as datas deste paciente por marcadores antes de gravar (`PerguntaPendente.resposta` e FAQ): data do exame -> {data_exame}; horário igual ao do exame -> {hora_exame}; "dd/mm/aaaa às HH:MM" N horas antes -> {N horas antes}; data N dias antes -> {N dias antes}. Só dentro de 31 dias antes do exame (`JANELA_DIAS_GENERALIZAR`) - data sem relação fica como está. O WhatsApp leva exatamente o texto aprovado.
- Telas sem paciente (Meu FAQ - lista, editar, adicionar): marcadores aparecem como "[data do exame]", "[horário do exame]", "[3 dias antes do exame]" (filtro Jinja `legivel` / `para_leitura`); ao salvar, `de_leitura` volta para marcador. Últimas respondidas mostra preenchido para o paciente da pergunta.
- Teste: `test_marcadores_resposta.py` (atualizado). Conferido no navegador.

## Opção "Salvar no Meu FAQ" na aprovação (2026-10-21, pedido do Silvan)

- Portal de atendimento e Perguntas pendentes (aprovar rascunho e responder pergunta sem IA): caixa "Salvar no Meu FAQ", marcada por padrão. Desmarcada: a resposta vai ao paciente, mas `perguntas_responder` não cria FaqItem nem agenda o aprendizado do FAQ do MedIA (resposta só deste paciente). Forms sem a opção (sem o campo oculto `opcao_faq`) mantêm o padrão de salvar. Botão "Responder e ensinar a IA" virou "Responder". A aprovação automática (aprovação desligada) continua salvando sempre.
- Correção junto: `_sincronizar_faq_da_pergunta_respondida` procurava o FAQ só pela pergunta original; desde a pergunta corrigida pela IA, o FAQ é gravado com `pergunta_faq` - agora procura pelas duas.
- Teste novo: `test_salvar_faq_flag.py`; `test_portal_atendimento_resumo.py` ajustado.

## WhatsApp: horário do exame nas listas (2026-10-21, pedido do Silvan)

- `whatsapp_conversa`: a lista "Você tem mais de um exame em preparo", o "Exame em foco" e o "Você também tem agendado" mostram data E horário ("29/10/2026 às 11:40") - antes só a data, e exames iguais no mesmo dia ficavam indistinguíveis.
- Teste: `test_marcadores_resposta.py`.

## FAQ do MedIA: toda resposta de médico vira item; o vetor escolhe (2026-10-21, decisão do Silvan)

- Antes (`base_aprendizado.aprender_com_resposta`): se a pergunta generalizada achava um item com nota >= 0,85, só ATUALIZAVA quando o médico tinha editado e o árbitro achava muito diferente (prazos não contavam) - na prática muita resposta não entrava (ex.: "Que horas tenho que chegar na clínica?").
- Agora: depois de generalizar (Claude) e passar no filtro de dados pessoais, SEMPRE cria item novo (origem medico, não revisado), exceto se for praticamente idêntico - mesmo texto de pergunta e resposta, ou vetor de pergunta+resposta (mesmo formato do vetor dos itens) com similaridade >= 0,95 (`base_conhecimento.item_quase_identico`, `LIMIAR_QUASE_IDENTICO`). O vetor calculado já é gravado no item novo. Não há mais atualização automática de item existente (o dono corrige/desativa no painel); `editou` ficou sem efeito; `LIMIAR_ATUALIZACAO` saiu.
- Busca (`buscar_na_base`): em empate de nota (2 casas), prefere item revisado e depois o mais recente (`_ordenar`).
- Painel do dono: texto do interruptor "Aprender com as respostas dos médicos" atualizado.
- Testes: `test_base_aprendizado.py` (cenários reescritos), `test_base_conhecimento.py` (desempate e quase idêntico).

## Excluir médico apaga o Meu FAQ dos exames dele (2026-10-21, pedido do Silvan)

- `exclusao_usuario.excluir_usuario_e_dados`: os FaqItem ligados aos exames próprios do médico (apagados junto) agora são APAGADOS - antes só perdiam o exame_id, e item sem exame vira FAQ geral do grupo (as respostas sobre o preparo dele passariam a responder perguntas de exames de outros médicos). FAQ geral do grupo criado por ele (sem exame) continua; FAQ do MedIA continua (só perde o vínculo do autor, decisão anterior).
- Teste: `test_exclusao_usuario.py`.

## Filtros nas telas de FAQ (2026-10-21, pedido do Silvan)

- FAQ do MedIA (médico, `base_compartilhada`): o select de exame só lista tipos de exame com itens ativos (`tipos_com_itens`; o "Sugerir um item novo" continua com todos); busca por texto livre (`q`) na pergunta e na resposta. Corrigido também o `</form>` que faltava no filtro.
- Meu FAQ (`faq_lista`): filtro por exame - só os exames do médico que têm item, mais "Geral (sem exame)" se houver - e busca por texto livre (`q`), que também acha o texto legível dos marcadores ("horário do exame"). "Limpar" volta à lista completa.
- Busca (`routes_medico._contem_busca`): todas as palavras digitadas precisam aparecer, sem diferenciar acento, maiúscula e pontuação (`faq_engine.normalizar`).
- Teste novo: `test_faq_filtros.py`.

## Pedido de exclusão da conta (2026-10-21, pedido do Silvan)

- Meus dados (médico/secretária, depois de confirmar a senha): card "Excluir minha conta" com o botão "Solicitar exclusão da conta" - janela com o motivo (obrigatório). Com pedido aberto, o card mostra a data e o motivo e permite "Cancelar pedido". Rotas `auth.solicitar_exclusao` / `auth.cancelar_solicitacao_exclusao` (404 para outros tipos de conta).
- Modelo novo `SolicitacaoExclusao` (tabela `solicitacoes_exclusao`, criada pelo db.create_all na subida - conferido em PostgreSQL): usuario_id, nome e e-mail copiados, motivo, status pendente/concluida/descartada/cancelada, criado_em, resolvido_em. `Usuario.solicitacao_exclusao_pendente`.
- Área do dono: aba Usuários (dashboard) e /dono/usuarios mostram "Pedidos de exclusão de conta" (`dono/_solicitacoes_exclusao.html`) com data, usuário, motivo, "Excluir conta" (mesma ação `dono.usuario_excluir`, com a senha do dono e os mesmos bloqueios) e "Descartar pedido" (`dono.solicitacao_exclusao_descartar`). Badge com a quantidade na aba Usuários.
- Ao excluir a conta (`exclusao_usuario.excluir_usuario_e_dados`), o pedido fica "concluida", sem o vínculo com a conta (nome e motivo continuam como registro).
- Teste novo: `test_solicitar_exclusao.py`.

## Terceira IA desligada: some também das perguntas já na fila (2026-10-21, relatado pelo Silvan)

- O interruptor "Usar a base de conhecimento como terceira IA" já era respeitado na hora em que a pergunta chega (`ia_preparo._aplicar_base_de_conhecimento` -> `base_ativa()`), mas a sugestão fica gravada na PerguntaPendente (`resposta_bruta_base`) - perguntas que chegaram com ela ligada continuavam mostrando "Sugestão do FAQ do MedIA" e o aviso de divergência depois de desligar.
- Agora `PerguntaPendente.base_visivel` (sugestão gravada E base ligada agora) controla a exibição no portal e em Perguntas pendentes. O rascunho final não muda (se ele veio da base, continua como está).
- Teste: `test_salvar_faq_flag.py`.

## Carga inicial do FAQ do MedIA guardada à parte; o FAQ fica só com o que os médicos respondem (2026-10-21, decisão do Silvan)

- Motivo: as respostas da carga inicial (baixadas da internet, origem "internet", ~866 itens) divergiam muito das respostas das IAs. Decisão: guardá-las numa tabela à parte, sem uso por enquanto, e deixar o FAQ do MedIA crescer só com as respostas dos médicos (aprendizado) e do dono; análise futura de como usar a terceira IA.
- Tabela nova `base_conhecimento_arquivo` (modelo `BaseConhecimentoArquivo`, criada pelo db.create_all): cópia dos itens com texto, fonte, revisado, autor, vetor (embedding + modelo, para não recalcular se voltarem), vezes usada, criado_em, arquivado_em e o id original.
- `base_conhecimento_padrao.arquivar_carga_inicial(db)`: move todos os itens origem "internet" para o arquivo e apaga da principal; antes solta as referências (PerguntaPendente.base_item_id -> NULL; sugestões de médicos de ALTERAÇÃO desses itens ficam com item_id NULL, ou seja, viram sugestão de item novo; histórico de edição desses itens é apagado). Idempotente. Itens de origem medico/dono ficam.
- `migrar_banco.py`: NÃO semeia mais a carga inicial (`semear_base_conhecimento` continua existindo, só usado nos testes) e chama `arquivar_carga_inicial` a cada deploy. Validado em PostgreSQL: 866 movidos, principal 0; segunda execução move 0.
- Atenção: vale para o media-prod também no próximo PR dev -> main.
- Teste novo: `test_base_arquivo.py`.

## Deploy do media-dev falhou na migração do arquivo do FAQ do MedIA - corrigido (2026-10-21)

- Log do deploy (commit 6899df1): `INSERT INTO base_conhecimento_arquivo ... SELECT p0::INTEGER ... (425498 characters truncated)` -> `OperationalError: consuming input failed: SSL error: unexpected eof while reading`. A 1ª versão de `arquivar_carga_inicial` trazia os 866 itens para o Python e mandava UM INSERT com todos (cada vetor ~30 mil caracteres, ~26 MB num comando só); o Postgres do plano Free derrubou a conexão (o app no ar também recebeu "Connection refused" por alguns instantes). A transação voltou atrás - nada foi perdido.
- Correção: tudo no próprio banco (`INSERT ... SELECT` + UPDATE/DELETE) em lotes de 50 ids, um commit por lote; se cair no meio, o próximo deploy continua de onde parou (só move o que ainda está na principal e não está no arquivo). Validado em PostgreSQL com vetores de 1536 posições nos 866 itens: 1,6 s, 866 no arquivo (todos com vetor), 0 na principal.

## "Apagar todos os dados" dava 500 (2026-10-23, relatado pelo Silvan)

- Causa (reproduzida em PostgreSQL): `app/limpar_dados.apagar_todos_os_dados` não conhecia tabelas criadas depois dela - `ForeignKeyViolation` em `contagem_perguntas_dia` (e também `solicitacoes_exclusao`, `mensagens_suporte`, `notificacoes` apontando para usuários apagados).
- Correção: apaga contador de perguntas/dia, pedidos de exclusão, "Fale com a gente" e notificações de quem não é dono (as do dono ficam); FAQ do MedIA, sugestões de médicos e sugestões de tipo de exame ficam, só perdem o vínculo do autor (mesma regra da exclusão de uma conta).
- Teste novo: `test_limpar_dados.py`, com chave estrangeira LIGADA no SQLite (PRAGMA foreign_keys=ON) - falha com o código antigo, passa com o novo. Ao criar tabela nova que aponte para usuário/paciente/exame, lembrar de tratar aqui e em `app/exclusao_usuario.py`.

## "Apagar todos os dados" também limpa o FAQ do MedIA vindo de médicos (2026-10-23, pedido do Silvan)

- `limpar_dados.apagar_todos_os_dados`: apaga os itens do FAQ do MedIA com origem "medico" (e o histórico deles), todas as sugestões de médicos (`BaseConhecimentoSugestao`, `TipoExameSugestao`). Ficam os itens cadastrados pelo dono e o arquivo da carga inicial (`base_conhecimento_arquivo`). Texto do botão/janela no painel atualizado.
- Teste: `test_limpar_dados.py`; conferido também em PostgreSQL.

## Chat de ajuda sobre o uso do app (2026-10-23, pedido do Silvan)

- Botão flutuante "Ajuda" (canto inferior direito) em todas as telas da EQUIPE (médico/secretária; não para dono/paciente; escondido dentro de janelas embutidas). Abre um chat; a conversa fica só na aba do navegador (sessionStorage). Código no fim de `base.html`.
- `app/ajuda_app.py`: MANUAL do app (texto, por tela - ATUALIZAR quando uma tela mudar), `PROMPT_SISTEMA` (só uso do MedIA; nada médico/preparo; não vê dados de paciente; não inventa telas), `TELAS` (endpoint -> nome da tela atual, enviado junto) e `responder()` - chama a IA escolhida pelo dono (`PlataformaConfig.ia_ajuda_app`: Claude/ChatGPT/Gemini; migração ADD COLUMN), com as últimas 6 mensagens dos últimos 30 min como contexto; custo em ChamadaIA tipo "ajuda_app". Sem resposta no manual, a IA começa com `AJUDA_NAO_SEI` -> tela mostra "Enviar para o suporte".
- Rotas: `medico.ajuda_perguntar` (POST JSON /equipe/ajuda), `medico.ajuda_enviar_suporte` (cria MensagemSuporte categoria duvida, uma vez só). Dono: `dono.configuracoes_ia_ajuda` (card "IA da ajuda do app" em Configurações) e `dono.ajuda_app_perguntas` (menu "Ajuda do app": perguntas feitas, filtro "só as que a IA não soube").
- Modelo novo `AjudaMensagem` (tabela `ajuda_mensagens`, create_all): pergunta, resposta, tela, provedor, nao_soube, enviada_suporte. Apagada na exclusão do usuário e no "Apagar todos os dados".
- Teste novo: `test_ajuda_app.py`. Conferido no navegador (computador e celular). Migração conferida em PostgreSQL.

## Lista de medicamentos da ANVISA, importada à mão (2026-10-23, pedido do Silvan)

- Objetivo: o sistema saber o princípio ativo de nomes comerciais que as IAs não conhecem (caso Poviztra = semaglutida). Fonte: dados abertos da ANVISA, arquivo `DADOS_ABERTOS_MEDICAMENTOS.csv` (https://dados.anvisa.gov.br/dados/DADOS_ABERTOS_MEDICAMENTOS.csv - não acessível do ambiente do Claude; formato/colunas a confirmar com o arquivo real). O dono baixa e importa à mão (sem custo de IA).
- Painel do dono > menu "Medicamentos (ANVISA)" (`dono.medicamentos_anvisa`): mostra o total e a data da última importação, importa o CSV (substitui a lista inteira) e tem "Testar um nome".
- `app/medicamentos_anvisa.py`: `importar_csv` (ponto e vírgula ou vírgula; UTF-8 ou Latin-1 detectado sem montar o texto todo; colunas pelo nome do cabeçalho - NOME_PRODUTO e PRINCIPIO_ATIVO obrigatórias, SITUACAO_REGISTRO/CLASSE_TERAPEUTICA/EMPRESA_DETENTORA_REGISTRO opcionais; um registro por par nome/princípio ativo; lê e grava em lotes de 1000; só apaga a lista atual quando já tem o primeiro lote válido) e `buscar(nome)` (sem acento/maiúscula, válidos primeiro). Carga de teste: 60 mil linhas em ~3 s, +22 MB de memória.
- Modelo novo `MedicamentoAnvisa` (tabela `medicamentos_anvisa`, create_all). Não é apagada pelo "Apagar todos os dados" (dado da plataforma, como a configuração).
- Teste novo: `test_medicamentos_anvisa.py`.

## A IA nunca chuta + lista da ANVISA nas respostas (2026-10-23, regra do Silvan)

- Caso: "Preciso parar o Poviztra?" (semaglutida) - Claude e ChatGPT responderam como se fosse varfarina.
- `PROMPT_SISTEMA` (`app/ia_preparo.py`): "REGRA PRINCIPAL - NUNCA CHUTE" (medicamento, alimento, bebida, produto, exame: só afirma o que é com certeza). Nome que a IA não reconhece com certeza e que não está no preparo nem na lista da ANVISA: não deduz por semelhança, classe "provável" nem histórico, não diz se pode ou não; responde "Não reconheci ... pode informar o nome da embalagem ou o princípio ativo?" com o marcador novo `MARCADOR_NAO_RECONHECIDO` (`NAO_RECONHECIDO_REVISAR`) - removido do texto e com revisão obrigatória do médico, igual a MEDICAMENTO_NAO_CADASTRADO/CONHECIMENTO_GERAL (`MARCADORES_REVISAO`). Identificar pela marca só com certeza; o histórico nunca serve para deduzir o que é um nome novo.
- Validadora: ao corrigir a digitação, nunca troca nome de medicamento/marca/produto (mesmo desconhecido) por outro.
- Lista da ANVISA no contexto: `app/medicamentos_anvisa.contexto_medicamentos(pergunta)` procura na tabela os nomes citados - cada palavra de 4+ letras fora do dicionário de português (palavra comum como "calma" não conta) e pares de palavras vizinhas ("AAS Protect", que vence a palavra solta); até 5 nomes, até 3 princípios cada, ativos primeiro. `_responder_com_duas_ias` acrescenta ao contexto das IAs "Medicamentos citados na pergunta, segundo a lista oficial da ANVISA: - POVIZTRA = SEMAGLUTIDA (classe: ...)", e o prompt diz que essa lista é a fonte da verdade. Falha na consulta só tira a ajuda (log + rollback), não derruba o chat.
- Teste novo: `test_ia_nunca_chuta.py`.

## "Posso comer pepino?" virou "não reconheci" - ajuste da regra de não chutar (2026-10-24, relatado pelo Silvan)

- Caso: Claude respondeu "não identifiquei o pepino... é o pepino mesmo?", ChatGPT respondeu "NÃO_RECONHECIDO_REVISAR Não reconheci o alimento pepino" (marcador com acento: não foi reconhecido e apareceu na tela) e a síntese mandou "confirme com a secretaria".
- `PROMPT_SISTEMA`: "reconhecer" é saber o que o item é, não ele estar no preparo. Alimento/bebida/medicamento comum é reconhecido mesmo sem estar escrito: a IA confere item ou categoria do preparo (pepino = legume com casca e sementes) e, se o preparo não cobre, responde com a orientação geral do tipo de exame (CONHECIMENTO_GERAL_REVISAR, que agora vale também para alimento/bebida comum). O "não reconheci" fica só para nome que a IA não sabe o que é.
- Marcadores escritos com acento, minúscula, espaço no lugar de "_" ou em negrito (`NÃO_RECONHECIDO_REVISAR`, `**nao_sei_encaminhar**`) agora são entendidos: `_normalizar_marcadores` nas 3 `_perguntar_*`.
- Síntese (`_sintetizar_resposta`): nunca recomenda confirmar com secretaria/clínica/médico; contradição -> fica com o mais seguro sem afirmar o ponto de dúvida; se uma IA não reconheceu e a outra identificou com clareza, usa a que identificou.
- Tela: situação nova `respondeu_nao_reconhecido` (`_extrair_marcador_medicamento_nao_cadastrado` devolve o próprio marcador); sugestão com "(não reconheceu o nome)" e aviso próprio ("Uma IA não reconheceu um nome citado...") no portal de atendimento e em Perguntas (`PerguntaPendente.ia_nao_reconheceu`), em vez de "conhecimento geral".
- Testes: `test_ia_nunca_chuta.py` ampliado.

## Sem "não está cadastrado no preparo" nas respostas; Wegovy = Ozempic pelo princípio ativo (2026-10-24, pedido do Silvan)

- Caso: "Wegovy" (semaglutida) com o preparo tendo "Ozempic, Mounjaro, Trulicity ou similares: suspender 14 dias". As IAs responderam "O Wegovy não está cadastrado no preparo deste exame..." (Silvan pediu para tirar esse tipo de frase) e trataram como não cadastrado.
- `PROMPT_SISTEMA`: nunca escrever ao paciente que algo "não está cadastrado / não consta no preparo / não está nas orientações / não está na lista"; a regra do medicamento não cadastrado não pede mais para dizer isso. Mesmo princípio ativo de um item do preparo (ou coberto por "ou similares" da mesma classe) = é o item do preparo: responde direto com o prazo dele, sem marcador. A síntese das 2 IAs segue a mesma regra.
- Contexto: cada medicamento do preparo (suspensos e mantidos) ganha "(princípio ativo segundo a ANVISA: SEMAGLUTIDA; TIRZEPATIDA)" quando os nomes dele estão na lista da ANVISA (`_principios_anvisa`), então a comparação Wegovy x Ozempic fica pelo princípio ativo dos dois lados.
- Teste: `test_ia_nunca_chuta.py` ampliado.

## Respostas sem tom de incerteza ("Em geral...") (2026-10-24, pedido do Silvan: "não gosto de incerteza")

- `PROMPT_SISTEMA`: "TOM DAS RESPOSTAS" - sempre direto e afirmativo, sem "em geral", "geralmente", "normalmente", "costuma", "na maioria dos casos"...; a resposta passa pela aprovação do médico e vale como orientação da clínica. Não autoriza chutar: sem certeza, usa os marcadores. Exemplos do prompt reescritos no tom direto ("Chegue de 30 a 60 minutos antes...").
- Síntese das 2 IAs com a mesma regra.
- Rede de segurança `_tirar_incerteza`: tira "Em geral," / "Geralmente," / "Normalmente," / "Via de regra," etc. do começo das frases (nas sugestões de cada IA e na síntese).
- O aviso amarelo "conhecimento geral" continua na tela do médico (é para ele revisar), não vai ao paciente.
- Ajuste (2026-10-24): "O exame dói." passou a receber "não sei" das 2 IAs - sem poder dizer "em geral", elas preferiram não responder. O prompt agora diz que o que é bem estabelecido para o tipo de exame (sedação, sem dor durante, gases depois) é conhecimento certo, a ser respondido em tom direto pela regra do conhecimento geral; nunca trocar uma resposta conhecida por NAO_SEI por causa do tom; o que varia de pessoa para pessoa é dito de forma direta ("alguns pacientes sentem..."). "Se o exame dói / se tem sedação" entrou nos exemplos do conhecimento geral.

## Preparo original do médico (PDF) no link do WhatsApp (2026-10-24, pedido do Silvan)

- Objetivo: o paciente acessar primeiro o preparo como o médico escreveu; a linha do tempo fica como segunda opção. Decisões do Silvan: "original" = PDF do médico; só na página do link do WhatsApp (por enquanto não na área do paciente logado).
- Modelo novo `PreparoPdfOriginal` (tabela `preparo_pdfs_originais`, create_all): um PDF por modelo de preparo (`PreparoModelo.pdf_original`, apagado junto com o modelo), guardado no banco (o disco do Render não é permanente), máx. 10 MB, conteúdo `deferred`. `app/preparo_pdf_original.py`: validação, PDF pendente da importação, `aplicar_no_modelo`, `resposta_pdf_original`.
- Formulário do modelo de preparo (novo e editar): bloco "Preparo original (PDF)" - anexar, trocar, abrir e remover. Ao IMPORTAR um PDF para criar o modelo, o mesmo arquivo fica guardado como pendente (id na sessão) e a revisão já vem com "Usar o PDF importado como preparo original" marcado; ao salvar, vira o PDF do modelo. Pendentes esquecidos são apagados depois de 1 dia. Equipe abre em `medico.preparo_modelos_pdf_original` / `medico.preparo_modelos_pdf_importado`.
- Página do link (`paciente/preparo_publico.html`): com PDF, botões "Preparo do médico" | "Linha do tempo" e o cartão "Abrir o preparo (PDF)" / "Baixar" no topo; a linha do tempo vem embaixo, com "Baixar a linha do tempo (PDF)". Sem PDF, a página fica como antes. Rota pública `paciente.preparo_publico_original` (mesmo token do link; `?baixar=1` para baixar).
- "Apagar todos os dados" e a exclusão de usuário tratam a tabela nova.
- Teste novo: `test_preparo_pdf_original.py` (validado também no Postgres local).

## "Exames & preparo" completo também no celular do médico (2026-10-24, pedido do Silvan)

- Antes, no celular, o menu do médico levava à tela de aviso ("cadastrar/editar só pelo computador"), que só permitia importar um PDF. Agora o menu leva à lista completa em qualquer tela: cadastrar, editar (todas as abas), importar PDF e anexar o preparo original.
- `base.html`: um item só de "Exames & preparo", sem a cópia `d-md-none`. `medico.preparo_modelos_aviso_mobile` ficou só para links antigos (GET redireciona para a lista; POST continua salvando uma importação aberta por lá); template `preparo_modelos_aviso_mobile.html` removido.
- Lista de modelos no celular: só o nome (com o médico criador embaixo) e os botões Editar/Remover; as colunas de detalhe aparecem a partir de tablet/computador (antes a tabela estourava a largura da tela).
- Teste ajustado: `test_preparo_importar_pdf_mobile.py`.

## Versão em página (HTML) do PDF do preparo, aprovada pelo médico (2026-10-24, pedido do Silvan - "opção 3")

- A IA transcreve o PDF original numa página para o celular (mesmo visual da linha do tempo); o médico revisa ao lado do PDF, corrige o texto e aprova; só então o paciente vê a página no link do WhatsApp (com "Ver o PDF original" / "Baixar o PDF" embaixo). Sem aprovação, o paciente continua vendo o cartão do PDF.
- `app/ia_pdf_html.py`: cadeia Gemini (PDF nativo) -> Claude (PDF nativo) -> ChatGPT (texto extraído); prompt de TRANSCRIÇÃO (sem resumir, omitir, completar ou trocar termos/números); `sanitizar_html` (allowlist: h2/h3/p/ul/ol/li/strong/em/br/tabela, sem atributos fora colspan/rowspan) aplicado ao que a IA devolve e ao que o médico edita; `conferir_fidelidade` (sem IA) lista números/palavras do PDF que não aparecem na página, mostrados em vermelho na revisão. Custo registrado como `pagina_pdf_preparo` ("Página do PDF de preparo" no painel de custo do dono). Roda em segundo plano (thread; >120s do gunicorn); "gerando" há mais de 10 min conta como erro.
- `PreparoPdfOriginal`: colunas `pagina_html`, `pagina_status` (None/gerando/revisar/aprovada/erro), `pagina_avisos`, `pagina_atualizada_em`, `pagina_aprovada_em`, `pagina_aprovada_por_id` (migrar_banco.py, ADD COLUMN IF NOT EXISTS - validado no Postgres local com a tabela já existente).
- Anexar um PDF novo (ou salvar um modelo com o PDF importado) já começa a gerar a página e mostra "Revise e aprove aqui". Tela `medico.preparo_modelos_pdf_pagina` (`/equipe/preparo-modelos/<id>/pdf-original/pagina`): texto editável (toque para corrigir), PDF ao lado (no celular, botão para abrir), "Aprovar e publicar", "Salvar sem publicar", "Tirar do ar", "Gerar de novo". Só quem pode editar o modelo aprova. O formulário do modelo mostra a situação da página.
- Ajuste (2026-10-24, pedido do Silvan): o botão "Baixar PDF" voltou ao topo da página do link, como era antes - com o PDF do médico anexado, baixa esse PDF; sem ele, o PDF da linha do tempo (que continua com o próprio botão na seção dela).
- Abas (2026-10-24, pedido do Silvan): na página do link, "Preparo do médico" e "Linha do tempo" funcionam como abas - cada uma mostra só o seu conteúdo (abre no do médico; `#linha-do-tempo` no endereço abre a outra). O "Baixar PDF" do topo baixa o PDF da aba aberta (o do médico ou o da linha do tempo); o botão separado "Baixar a linha do tempo (PDF)" saiu. Sem JS ou na impressão, as duas aparecem.
- Passo a passo (2026-10-26, pedido do Silvan - ficar claro que a página está sendo criada e que o médico precisa aprovar): componente `medico/_passos_pagina_pdf.html` com 3 passos (1 PDF anexado - 2 a IA monta a página, com spinner/erro - 3 você revisa e aprova, "Obrigatório"), usado na tela de revisão e no bloco "Preparo original (PDF)" do formulário (com o botão "Revisar e aprovar agora"). Ao salvar um modelo com PDF novo, o médico é levado direto à tela de revisão (flash "Passo 2 de 3...") em vez da lista; lá há faixa amarela "Falta a sua aprovação" com atalho para o botão de aprovar e "Concluir depois". Antes de salvar, o formulário explica o que acontece depois (3 passos). Na lista de modelos, selo "Página do celular: falta aprovar" / "gerando..." / "tentar de novo".
- Novo modelo em duas etapas (2026-10-26, pedido do Silvan - a tela cheia logo de cara confundia): `GET /equipe/preparo-modelos/novo` mostra só o cartão "Passo 1 de 2 - Comece importando o PDF do preparo" com o botão grande "Importar de um PDF" e o link "Prefiro preencher sem PDF" (`?manual=1`, formulário completo). Depois da importação (resposta de POST), aparece o formulário com UM aviso "Passo 2 de 2 - revise e salve" (nome da IA que leu o PDF, "confira cada aba", botão pequeno "Importar outro PDF"); o flash duplicado e o botão de importar solto saíram. O PDF não pode ser trocado nem removido pelo formulário: o importado é sempre guardado como preparo original (campo oculto `usar_pdf_importado`; sem checkbox nem "escolher arquivo") e o de um modelo existente também não tem remover/trocar (o seletor de arquivo só aparece quando o modelo ainda não tem PDF). O backend continua aceitando `remover_pdf_original`/`pdf_original` (usados em testes), só não há mais botão.
- Erro ao salvar não perde mais o formulário (2026-10-26, relatado pelo Silvan: nome de modelo repetido após importar o PDF devolvia o formulário vazio): `_sugestao_do_formulario(request.form)` reconstrói, a partir do que foi enviado, cortes, medicamentos (e mantidos), informações gerais (com horário), alimentos, exames proibidos, observações, nome, instruções, duração, tipo de exame e especialidade; usado quando o salvar de modelo NOVO ou EDITADO falha (só em POST). O PDF importado continua pendente e marcado. Teste de regressão em `test_preparo_pdf_original.py`.
- Tipo de exame: saiu a caixa "Mostrar exames de todas as especialidades" (pedido do Silvan, 2026-10-26); a lista continua filtrada pela especialidade escolhida em "Sua especialidade", que o médico pode trocar. Manual da Malu ajustado.
- PDF ao lado na revisão (2026-10-25, relatado pelo Silvan no tablet Android): o `<iframe>` não mostra PDF no Chrome do Android (aparecia só "pdf-original / Abrir"). Agora o PDF é desenhado na própria página com o pdf.js 3.11.174 (cdnjs), página por página, em qualquer tela; "Abrir o PDF em outra aba" fica como alternativa.
- Teste novo: `test_preparo_pdf_pagina.py` (IA simulada - a qualidade da transcrição com um PDF real ainda precisa ser conferida no media-dev).

## Ajuda do app vira a assistente "Malu", com botão destacado (2026-10-25, pedido do Silvan)

- `base.html`: o botão flutuante "Ajuda" virou "Fale com a Malu" (avatar "M" com bolinha verde, degradê verde-azulado, subtítulo "Dúvidas sobre o MedIA"; no celular só o nome). Pulsa até a pessoa abrir a primeira vez (localStorage `media_malu_vista`). Cabeçalho do chat: "Malu - Assistente do MedIA"; saudação "Oi! Eu sou a Malu...".
- `app/ajuda_app.py`: o prompt começa com "Você é a Malu"; o manual ganhou o PDF original do preparo, as abas do link do paciente, a versão em página e a revisão/aprovação, e que Exames & preparo funciona pelo celular.
- Posição (2026-10-25, pedido do Silvan): a Malu saiu do canto inferior e foi para a barra do topo, ao lado do menu (☰) e do logo - "Fale com a Malu" no computador/tablet, "Malu" no celular; o chat abre logo abaixo dela (canto superior esquerdo).
- Chat em modal (2026-10-25, pedido do Silvan - o painel solto ficou ruim no tablet): o chat da Malu abre num modal do Bootstrap como os outros do app (centralizado, fundo escurecido, fecha no X, no fundo ou com Esc); a conversa continua guardada na aba (sessionStorage).
- Teste: `test_ajuda_app.py` ampliado.

## Modelos de IA novos: Claude Sonnet 5.5 e Haiku 5.5, GPT-5 suportado (2026-10-25, decisão do Silvan)

- Motivo: o Claude Sonnet 4.5 (padrão até aqui) foi descontinuado pela Anthropic; Sonnet 5.5 custa menos por token (US$ 2/10 por milhão vs 3/15) e é mais capaz. Silvan quer manter mais de uma IA (Claude + ChatGPT/Gemini).
- `app/ia_modelos.py` (novo): padrões `MODELO_CLAUDE` = `claude-sonnet-5-5` (env `ANTHROPIC_MODEL`), `MODELO_CLAUDE_VALIDADOR` = `claude-haiku-5-5` (env nova `ANTHROPIC_MODEL_VALIDADOR`), `MODELO_OPENAI` (env `OPENAI_MODEL`, padrão ainda gpt-4o-mini). `criar_mensagem_claude`: nos modelos 5.x soma 4.000 tokens de folga ao max_tokens (o raciocínio, sempre ligado, usa a saída), manda `output_config.effort` (respostas ao paciente e síntese: medium; validador, divergência, ajuda, aprendizado, PDF: low) e, no Sonnet 5.5/Opus 5/Fable, o fallback do servidor (`fallbacks: "default"`, beta `server-side-fallback-2026-07-01`; se a conta não aceitar, segue sem). `texto_claude` ignora blocos de raciocínio/fallback e devolve vazio em recusa (`stop_reason: refusal`). `criar_chat_openai`: GPT-5/"o" usam `max_completion_tokens` (+ folga) e `reasoning_effort`.
- Todas as chamadas Claude/OpenAI passam por lá: chat do paciente, divergência (agora no Haiku), síntese, validador (Claude = Haiku 5.5), ajuda (Malu), aprendizado do FAQ, importação de PDF e página do PDF.
- `custo_ia.PRECOS_POR_MILHAO_TOKENS`: claude-sonnet-5-5 (2/10), claude-opus-5-5 (4/20), claude-haiku-5-5 (0,10/0,50) oficiais; gpt-5.4-mini (0,75/4,50) e gpt-5.4-nano (0,20/1,25) aproximados (conferir no painel da OpenAI).
- Cache de prompt NÃO ligado: o cache dura 5 min e cada gravação custa 25% a mais - com o volume atual de perguntas sairia mais caro. Reavaliar se o volume crescer.
- **No Render (media-dev e media-prod)**: trocar/remover `ANTHROPIC_MODEL=claude-sonnet-4-5` (se existir, ele manda) -> `claude-sonnet-5-5`; opcional `OPENAI_MODEL=gpt-5.4-mini` depois de conferir o nome exato no painel da OpenAI. Na área do dono, IA validadora = Claude (Haiku 5.5).
- Teste novo: `test_ia_modelos.py` (confere o pedido HTTP montado pelo SDK, sem rede).

## Busca na internet quando uma IA não reconhece um nome (2026-10-25, decisão do Silvan)

- `app/busca_internet.py`: com a busca LIGADA pelo dono (`PlataformaConfig.busca_internet_ativa`, padrão desligada; limite `busca_internet_limite_dia`, padrão 20), quando alguma IA responde "não reconheci" (situação `respondeu_nao_reconhecido`), `responder_com_ia` -> `_pesquisar_nome_nao_reconhecido`: pega o nome entre aspas da resposta (ou a 1ª palavra fora do dicionário da pergunta), pesquisa UMA vez com o Claude Sonnet 5.5 + ferramenta de busca da Anthropic (`web_search_20260209`, máx. 2 buscas, só em `DOMINIOS_PERMITIDOS`: gov.br, consultaremedios.com.br, medlineplus.gov, drugs.com, msdmanuals.com; país BR), resposta "Nome = o que é" ou NAO_ENCONTRADO (nunca chute). Achando, as 2 IAs respondem de novo com a linha no contexto e a resposta SEMPRE vai para o médico.
- Modelo novo `NomePesquisado` (tabela `nomes_pesquisados`, create_all): nome, resultado, fontes, status (pesquisado/confirmado/rejeitado); o mesmo nome nunca é pesquisado de novo. Rejeitado não entra mais no contexto.
- `PerguntaPendente.pesquisa_internet` (o que foi achado + fontes) - aviso azul "Pesquisa na internet: ..." no portal de atendimento e em Perguntas.
- Dono: card "Busca na internet quando a IA não reconhece um nome" (liga/desliga + máximo por dia) e menu "Nomes pesquisados" (confirmar, rejeitar, apagar = pesquisar de novo).
- Custo: `registrar_chamada_ia(..., custo_extra_usd=)` soma US$ 0,01 por busca (US$ 10/1.000, oficial) aos tokens; tipo de uso `busca_internet`.
- migrar_banco.py: `plataforma_config.busca_internet_ativa`, `busca_internet_limite_dia`, `perguntas_pendentes.pesquisa_internet` (validado no Postgres local).
- Teste novo: `test_busca_internet.py` (API simulada no nível HTTP, sem rede).

## Modelos das IAs escolhidos no painel do dono (2026-10-25, pedido do Silvan)

- Painel do dono > Configurações > card "Modelos das IAs": um campo por papel (Claude respostas/síntese/ajuda/PDF, Claude validador/divergência, ChatGPT, Gemini), com sugestões; mostra o modelo em uso agora e o que vale em branco. O que o dono informa vale mais que a variável de ambiente do servidor (ANTHROPIC_MODEL etc.), que vale mais que o padrão. Botão "Testar": manda "Responda apenas: ok" a cada modelo em uso e mostra quem respondeu, quem deu erro (com a mensagem) e quem está sem chave; o custo entra como "Teste de modelo".
- `app/ia_modelos.py`: `MODELOS` (campo, variável, padrão), `modelo(papel)`, `modelo_claude()`, `modelo_claude_validador()`, `modelo_openai()`, `modelo_gemini()`, `modelo_sem_painel()`; nome validado por `NOME_MODELO_VALIDO`. Todas as chamadas de IA usam as funções (as constantes MODELO_PADRAO etc. saíram).
- `PlataformaConfig.modelo_claude`, `modelo_claude_validador`, `modelo_openai`, `modelo_gemini` (migrar_banco.py; validado no Postgres local).
- Custo de IA (detalhe por usuário): rótulos por tipo de uso (validador, ajuda, aprendizado, busca na internet, teste de modelo, PDF...).
- Ajuste (2026-10-25, pedido do Silvan): os campos viraram listas de seleção ("Padrão (modelo do servidor)", as sugestões com o preço por milhão de tokens tirado de `custo_ia`, e "Outro..." que abre um campo para digitar; um modelo digitado continua aparecendo na lista).
- Perfis e junção (2026-10-25, pedido do Silvan, para vender um plano ~R$ 150/mês): novo papel `claude_sintese` (junção das respostas quando as 2 IAs divergem; coluna `modelo_claude_sintese`, env `ANTHROPIC_MODEL_SINTESE`, padrão Sonnet 5.5), separado das respostas para poder usar Haiku nas respostas e Sonnet só na junção. Botões "Perfis prontos" no card: **Essencial** (respostas e validador Haiku 5.5, junção Sonnet 5.5, ChatGPT gpt-5.4-nano; IA ~R$ 25 a 40 por médico/mês, 48 perguntas/dia) e **Completo** (respostas Sonnet 5.5, validador Haiku 5.5, junção Sonnet 5.5, gpt-5.4-mini; IA ~R$ 115 a 160). Qualidade do Haiku 5.5 nas respostas AINDA NÃO testada com as perguntas problemáticas (Poviztra, Wegovy, pepino, "o exame dói", nome inventado). Planos com preços diferentes por perfil no sistema (licença por plano) não foram feitos - hoje há um valor de licença só.
- Ajuste: o resultado do "Testar" aparece dentro do card (a tela rola até ele), não mais como mensagem no topo da página, que ficava fora da tela. Validado pelo Silvan no media-dev (2026-10-25): claude-opus-5-5, claude-sonnet-5-5 (validador), gpt-5.4-mini e gemini-flash-latest responderam.
- Com isso, não é mais preciso mexer no Render para trocar modelo (a variável antiga, se existir, só vale com o campo em branco).

## PDF do preparo como imagens na página do link (2026-10-26) - substitui a "versão em página" feita pela IA

Pedido do Silvan: em vez de a IA transcrever o PDF para texto (e o médico aprovar), cada página do PDF vira imagem e é publicada no link do WhatsApp. Sem IA, sem custo, sem aprovação, funciona com PDF escaneado.

- `app/preparo_pdf_paginas.py`: `gerar_paginas` (pypdfium2, até 30 páginas, JPEG qualidade 82) e `garantir_paginas` (gera na hora para PDFs anexados antes; PDF ilegível fica `imagens_erro` e cai no cartão Abrir/Baixar).
- Tabela nova `preparo_pdf_paginas` (criada pelo `db.create_all`); imagens ficam no banco. `PreparoPdfOriginal.pagina_status` passa a valer "imagens"/"imagens_erro"; as demais colunas `pagina_*` ficam sem uso.
- Rotas: `/paciente/preparo/<token>/pagina/<n>.jpg` e miniaturas no formulário do modelo.
- Página do paciente: aba "Preparo do médico" mostra as imagens (ampliar com os dedos) e a aba "Linha do tempo" continua; "Baixar PDF" baixa o original.
- Removidos: `ia_pdf_html.py`, tela de aprovação, passo-a-passo da página e o selo "Página do celular: falta aprovar". Dependências: pypdfium2, Pillow. Teste: `test_preparo_pdf_paginas.py`; Malu atualizada.
- Dúvida do Silvan (Remover desabilitado): é proposital, o modelo está em uso por exame(s).

PENDENTE DE TESTE (Silvan): importar PDF real, salvar, abrir o link no celular (imagens legíveis, aba Linha do tempo, Baixar PDF); modelo antigo com PDF gera as imagens na 1ª visita.

## Modelo de IA por ponto de uso + remover preparo sem agendamento (2026-10-26)

Pedido do Silvan: todo ponto do sistema que chama IA deve ser configurável no painel do dono, escolhendo o MODELO (não o nome da IA).

- `app/ia_modelos.py`: `PONTOS` (12 pontos: resposta_1, resposta_2, resposta_reserva, validador, divergencia, sintese, pdf_1/2/3, malu, aprendizado, busca), `provedor_do_modelo` (claude*/gpt*/o1,o3,o4*/gemini* -> empresa), `modelo_do_ponto` (painel > padrão), `modelo_padrao_do_ponto` (o que valia antes: provedores antigos + modelos por papel/env), `chamar_texto` (uma chamada para qualquer empresa, devolve texto/modelo/tokens/provedor).
- Coluna nova `plataforma_config.modelos_pontos` (JSON; migração em `migrar_banco.py`). As colunas antigas (`modelo_*`, `ia_chat_provedor_*`, `ia_validador_pergunta`, `ia_ajuda_app`) viram só o PADRÃO; sem escolha no painel nada muda.
- (agrupado por tema: respostas, PDF, ajuda/aprendizado, pesquisa) Painel do dono: os 4 cards antigos (IAs do chat, validador, ajuda, modelos) viraram um só, "Modelo de IA de cada ponto do sistema", com lista por ponto (preço + "Outro..."), Salvar, Testar (um teste por modelo distinto) e Perfis prontos (Essencial/Completo agora preenchem todos os pontos). Regras: 1ª e 2ª IA de empresas diferentes; reserva da terceira; busca só Claude (usa a ferramenta de busca da Anthropic). Rotas antigas `/configuracoes/ia-chat|ia-validador|ia-ajuda` removidas.
- Chamadas ligadas aos pontos: `ia_preparo.py` (respostas, reserva, validador, divergência, junção), `ia_pdf_preparo.py` (cadeia pdf_1..3; só o Gemini lê o PDF inteiro), `ajuda_app.py`, `base_aprendizado.py`, `busca_internet.py`.
- Remover modelo de preparo: agora só é bloqueado se houver AGENDAMENTO ligado a ele (`PreparoModelo.total_agendamentos`); exames que só o usam ficam sem preparo (confirmação avisa). A lista mostra "N agendamento(s) ligado(s)" ao lado do botão desabilitado.
- Testes: `test_ia_modelos.py` (reescrito para os pontos), `test_ajuda_app.py`, `test_preparo_remover.py` (novo).

PENDENTE DE TESTE (Silvan): painel do dono > Configurações: escolher modelos por ponto, Salvar, Testar; trocar a 1ª/2ª IA e conferir uma pergunta no WhatsApp; importar PDF; remover um preparo sem agendamento e um com agendamento.

## Respostas de sim/não e divergência (2026-10-26)

Caso "posso tomar Poviztra?": Claude respondeu "Não" e ChatGPT "Sim, deve ser suspenso", e o rascunho ficou condicional ("se o seu exame estiver dentro desse intervalo").
- PROMPT_SISTEMA: pergunta de sim/não começa por "Sim"/"Não" coerente com o resto; quando a resposta depende de QUANDO o paciente pergunta (suspensão de medicamento), não abre com Sim/Não e dá a regra direta com o marcador (`{14 dias antes}`), sem condicional. Mantém a resposta reaproveitável no FAQ (nada de data concreta do paciente).
- Checagem de divergência: "Sim" contra "Não" sempre conta como divergência.
- Testes em `test_ia_nunca_chuta.py`. PENDENTE DE TESTE (Silvan): repetir "posso tomar Poviztra?" e ver se o rascunho sai direto, com {data} trocada.

## Horário de Brasília nas telas (2026-10-26)

Pergunta recebida às 18:43 aparecia como 21:43: o servidor grava em UTC e as telas mostravam o valor cru.
- `app/fuso.py` (`utc_para_brasilia`, `agora_brasilia`) e filtro Jinja `hora_br`; todos os `*_em.strftime(...)` dos templates (criado_em, pago_em, pix_expira_em...) passaram a `|hora_br(...)`. Relatórios CSV/PDF, "Gerado em" e o selo "Próximo" da lista de agendamentos usam o horário de Brasília. `Agendamento.data_hora` NÃO é convertido (já é o horário marcado).
- Síntese das respostas: mantém os marcadores ({14 dias antes}...) e não cria condicional ("caso falte menos de 14 dias") - visto no teste do Poviztra.
- Teste: `test_fuso_brasilia.py`. PENDENTE DE TESTE (Silvan): hora de "Recebida em" bate com o relógio; repetir o Poviztra.

## Monitor de perguntas na área do dono (2026-10-26)

Pedido do Silvan: ver todas as perguntas dos pacientes, respostas sugeridas pelas IAs, se a frase foi corrigida, resposta final, se consultou internet/ANVISA etc.
- Tabela nova `monitor_perguntas` (model `MonitorPergunta`, criada pelo `create_all`; SEM chaves estrangeiras de propósito). Um registro por pergunta que chega ao fluxo de IA (WhatsApp e área web do paciente): original e frase corrigida, validação, desfecho (faq / ia_aguardando / ia_automatica / pendente / sem_sentido / fora_do_exame), respostas de cada IA e modelos usados, ANVISA (texto da lista), internet, divergência/junção, rascunho, resposta final (FAQ/automática gravada na hora; da fila do médico vem de `PerguntaPendente`).
- `app/monitor_perguntas.py`: `anotar()` (as funções de `ia_preparo.py` deixam anotações no contexto da requisição) e `registrar()` (chamado em `whatsapp_conversa._responder_pergunta` e no chat de `routes_paciente`); nunca derruba o chat.
- Tela `/dono/monitor-perguntas` (menu "Monitor de perguntas"): filtros por texto, período, desfecho, canal, ANVISA, internet, frase corrigida, IAs divergiram; totais; "Detalhes" por pergunta; paginação de 50. `limpar_dados` apaga o monitor.
- Não entram no monitor: mensagens barradas pelas regras fixas ANTES da IA (ex.: "asdkjh qwe", reagendamento, conversa social). Só perguntas anteriores a esta versão não aparecem.
- Teste: `test_monitor_perguntas.py`. PENDENTE DE TESTE (Silvan): fazer 2-3 perguntas no WhatsApp (uma com erro de digitação, uma com medicamento) e abrir o Monitor.

## FAQ guarda quem respondeu (2026-10-26)

- `faq_itens.respondido_por_id` (FK usuarios, SET NULL) e `respondido_em` (migração em `migrar_banco.py`). Gravados ao aprovar uma pergunta com "Salvar no Meu FAQ" e ao adicionar item manual; vazios na aprovação automática (ninguém revisou). `criado_por` (texto) continua.
- Aparece só na área da equipe: coluna "Respondido por" do Meu FAQ (nome atual + data) e, no Monitor do dono, o nome de quem aprovou a resposta final. Não aparece para o paciente. Itens antigos mostram só o nome de `criado_por`, sem data.
- Teste em `test_monitor_perguntas.py`. PENDENTE DE TESTE (Silvan): aprovar uma pergunta com "Salvar no Meu FAQ" e ver a coluna.

## "Primeiros passos" do sininho abre em popup (2026-10-27)

- A notificação "Primeiros passos no MedIA" (`app/boas_vindas.py`) agora nasce com `popup=True`: depois do popup de boas-vindas, abre como janela na tela seguinte e só fecha no "Entendi" (que marca como lida). Passo a passo com uma etapa por linha.
- Também em popup: o aviso "Modelo de preparo cadastrado" (próximo passo: agendar o paciente de teste), criado em `routes_medico.preparo_modelos_novo` com `popup=True`; a migração marca as não lidas.
- Clicar numa notificação no sininho agora abre a MENSAGEM INTEIRA num popup (`#modalNotificacao` em `base.html`), com o botão "Clique aqui para ..." (texto por destino em `Notificacao.ACOES`; só leitura quando o destino é o painel). Abrir o popup marca como lida (`POST /equipe/notificacoes/<id>/lida`); o botão vai por `notificacao_abrir`.
- `migrar_banco.py` marca como popup quem ainda não leu essa notificação (médicos já cadastrados que não abriram o sininho).
- Teste em `test_boas_vindas_medico.py`. PENDENTE DE TESTE (Silvan): cadastrar um médico novo e conferir os dois popups em sequência.

## Parâmetro "Confiar na IA fora do preparo/FAQ" (2026-10-27)

Antes: com a aprovação do médico DESATIVADA, respostas que a IA tirou de fora do preparo e do FAQ (conhecimento geral, medicamento/nome não cadastrado, divergência com a base: `exige_revisao_medicamento`/`exige_revisao_base`) continuavam indo SEMPRE para a fila do médico.
- Novo parâmetro `confiar_ia_fora_do_preparo` (padrão desligado) em `Grupo` e em `Usuario` (conta solo); migração em `migrar_banco.py`. Função `confia_na_ia_fora_do_preparo` em `routes_paciente.py`, usada no chat web e no WhatsApp: com a aprovação desativada E o parâmetro ligado, essas respostas vão direto ao paciente (e entram no FAQ como qualquer aprovação automática).
- Painel do médico: segundo interruptor abaixo de "Exigir minha aprovação..." (travado enquanto a aprovação estiver ativada); rota `medico.perguntas_configuracao_confiar_ia`.
- Exceção: "Não reconheci ..." (`respondeu_nao_reconhecido`) e "a IA não soube" nunca vão direto, mesmo confiando.
- Atenção: ligado, a IA responde direto o que NÃO está no preparo (ex.: "posso tomar nimesulida?") - é a escolha do médico.
- Teste: `test_confiar_ia.py` (web). O caminho do WhatsApp usa a mesma regra. PENDENTE DE TESTE (Silvan): ligar e perguntar algo fora do preparo.

## Tela "Aprovação rápida" do médico (2026-10-27)

- `/equipe/aprovacao-rapida` (`medico.aprovacao_rapida`, menu lateral "Aprovação rápida", antes do Portal de atendimento rápido): tudo que espera o médico em GRADE de cartões (CSS grid, `medico/aprovacao_rapida.html`). Mesmas perguntas/permissões de `perguntas_pendentes`.
- Ordem: por data de recebimento, da mais antiga para a mais nova (com e sem rascunho misturados).
- Cartão: paciente, exame, hora, pergunta (e a frase corrigida), selos (conhecimento geral, não reconheceu, internet, base diverge, erro de IA), rascunho da IA editável (com as datas do paciente), "Ver o que cada IA respondeu", "Salvar no Meu FAQ" e "Aprovar e enviar". Perguntas sem rascunho (IA não soube) aparecem em vermelho para digitar.
- Aprovar por fetch na MESMA rota `perguntas_responder` (`X-Requested-With: fetch` devolve JSON, descarta os flashes e recusa pergunta já respondida), sem sair da tela; o cartão some e o contador baixa. Em lote: marcar cartões com rascunho + "Aprovar marcadas" (sequencial, com confirmação).
- O aviso de nova pergunta ao médico (WhatsApp texto livre e push, `push_notificacoes.py`) agora leva direto a esta tela (antes: portal).
- Malu conhece a tela. Teste: `test_aprovacao_rapida.py`. PENDENTE DE TESTE (Silvan): aprovar um cartão e um lote no celular e no computador.

## IA responde sobre a condição de saúde do paciente (2026-10-27)

Caso "estou com um machucado na perna, posso ir assim?": as duas IAs responderam "não sei" porque o prompt proibia diagnóstico/tratamento e fora do preparo. Pedido do Silvan: sem esse bloqueio, e valendo a qualquer momento (não só no dia do exame).
- Nova regra CONDIÇÃO DO PACIENTE no `PROMPT_SISTEMA`: sintoma, ferida, gripe, febre, menstruação, gravidez, alergia... + "posso fazer/ir assim?" -> rascunho direto com `CONHECIMENTO_GERAL_REVISAR` (sem diagnóstico, tratamento ou medicamento); só doença sem relação com o exame continua NAO_SEI. As outras regras apontam para ela.
- Revisão do médico: o marcador exige revisão, EXCETO se o médico ligou "Confiar na IA fora do preparo/FAQ" (escolha dele). Teste de prompt em `test_ia_nunca_chuta.py`. PENDENTE DE TESTE (Silvan): repetir a pergunta do machucado e ver se vem rascunho.

## Alterar o valor de um mês da licença (2026-10-27)

Problema: o valor de cada mês (`LicencaPagamento.valor`) é uma FOTOGRAFIA do valor mensal do médico quando o mês nasceu; mudar o valor do médico não altera meses já criados e o calendário não tinha como corrigir um mês (gerou R$ 150 e o Silvan queria R$ 1 para testar o Mercado Pago).
- Calendário do dono (`/dono/usuarios/<id>/licenca/pagamentos`): meses NÃO pagos ganharam campo + botão "Alterar" (`dono.usuario_licenca_pagamento_valor`). Apaga a cobrança antiga (link Checkout e Pix) porque foi gerada com o valor velho; depois "Gerar cobrança" cria outra com o novo valor. Mês pago não muda. Teste: `test_licenca_valor_mes.py`.
- Log do Mercado Pago: `_conferir` em `mercadopago_integration.py` registra status e corpo quando o MP recusa uma chamada (preferência, Pix, consulta) - antes só aparecia "400 Client Error". Para diagnosticar "Não foi possível gerar o Pix agora", ver o log do Render: "Mercado Pago recusou a chamada: status=... corpo=...". Teste: `test_mp_erro_detalhado.py`.
- As mensagens de falha ("Não foi possível gerar o Pix/link/cobrança...") agora acrescentam " (Mercado Pago: código 403 - motivo)" via `descrever_erro`, para diagnosticar sem abrir o log.
- Diagnóstico do Pix em produção (logs do media-prod, 2026-10-27): 401 em `/v1/payments` e 403 em `/checkout/preferences` = token recusado pelo Mercado Pago (token errado/de teste, Public Key no lugar do Access Token, credenciais de produção não ativadas). A assinatura do webhook passou (o sistema chegou a consultar o pagamento). `_access_token` agora limpa espaços/aspas do valor da variável.
- Lembrete: o teste do Mercado Pago em PRODUÇÃO é em media.med.br (o print do Silvan estava em dev.media.med.br).

## Nota fiscal (NFS-e) da licença emitida pelo MedIA (2026-10-27)

Pedido do Silvan: o sistema emite a nota fiscal da licença. Antes só existia a tela "Dados Fiscais" por Grupo (inscrição, certificado, token), sem nenhuma emissão e fora do menu - não serve: o emitente aqui é a EMPRESA DA PLATAFORMA e o tomador é o médico.
- **Emitente** (dono): menu "Nota fiscal" (`dono.nota_fiscal`, `dono/nota_fiscal.html`): emissor (Desligado / Focus NFe / Simulação), ambiente (homologação/produção), token (criptografado, nunca volta à tela), CNPJ, IM, IBGE, item LC 116, código tributário, CNAE, alíquota ISS, Simples, descrição ({mes}). Colunas `plataforma_config.nfse_*`.
- **Tomador** (médico): `usuarios.fiscal_*` (CNPJ opcional + razão social, CEP, rua, número, complemento, bairro, cidade, UF, IBGE). Preenchido no cadastro (opcional) e em Meus dados (`auth/_dados_fiscais.html`, `nfse.aplicar_dados_fiscais`: valida CNPJ, completa endereço e código do município pelo CEP via ViaCEP). Colunas `fiscal_*` de propósito diferentes das antigas cep/rua que a limpeza LGPD zera a cada deploy. Minha licença avisa o que falta.
- **Emissão** (`app/nfse.py`): botão "Emitir nota" nos meses PAGOS do calendário do dono (`dono.usuario_licenca_pagamento_nota`), "Atualizar" enquanto processa; status/número/link em `licenca_pagamentos.nf_*`. Focus NFe: POST `/v2/nfse?ref=`, GET `/v2/nfse/{ref}`, auth Basic (token, ""). Médico vê/baixa a nota em Minha licença. Simulação gera nota fictícia sem rede.
- **Certificado digital A1 importado no sistema** (pedido do Silvan: sem Focus): tela "Nota fiscal" do dono tem a área do certificado (`dono.nota_fiscal_certificado`): valida que abre com a senha, lê CNPJ/titular/validade, guarda arquivo e senha CRIPTOGRAFADOS (`plataforma_config.nfse_cert_*`), avisa quando vence em menos de 30 dias e quando o CNPJ difere do emitente; dá para trocar/remover. FALTA a transmissão direta (assinar o XML e enviar à prefeitura/NFS-e nacional com esse certificado) - depende do município e do layout oficial (docs gov.br não acessíveis nesta sessão). O caminho Focus NFe continua no código, mas não é o desejado.
- **Focus NFe REMOVIDO (2026-10-28, pedido do Silvan)**: saíram o campo de token, a opção de emissor, o payload/POST/GET do Focus e o botão "Atualizar". Emissores que restam: Desligado e Simulação (a opção "Certificado digital (em desenvolvimento)" aparece desabilitada). A coluna `plataforma_config.nfse_token_cripto` continua no banco (criada antes), sem uso no modelo.
- **STANDBY (2026-10-27, decisão do Silvan)**: a empresa que vai vender o sistema ainda não existe oficialmente (sem CNPJ, município, certificado). A emissão de NFS-e fica pausada. Retomar quando houver empresa: (1) saber o município/regime; (2) liberar `www.gov.br` e `*.nfse.gov.br` na rede da sessão para ler o layout/XSD da NFS-e nacional; (3) implementar assinatura XML + envio direto com o certificado; (4) testar na produção restrita do governo. Nada disso afeta o resto do sistema: com o emissor "Desligado" (padrão) nenhum botão de emitir aparece.
- **ATENÇÃO / não validado com conta real**: a montagem do JSON segue a documentação da Focus NFe, mas cada prefeitura tem particularidades (código de serviço, alíquota, NFS-e nacional `/v2/nfsen` vs municipal `/v2/nfse`). Só foi testado com respostas simuladas (`test_nfse.py`). Validar em HOMOLOGAÇÃO com a conta e o certificado da empresa antes de ligar produção.
- PENDENTE (Silvan): contratar o Focus NFe e subir o certificado lá; preencher Nota fiscal no painel; médico preencher dados fiscais; testar com o mês de R$ 1 pago.

## GitHub Action "Publicar em produção" (2026-10-27)

Pedido do Silvan: publicar automaticamente. Decisão: testar e promover dev -> main sozinho, SÓ quando ele mandar (botão Run workflow).
- `.github/workflows/publicar_producao.yml` (workflow_dispatch; input `publicar`, padrão ligado; desmarcar = só testar): job `testar` (Python 3.13, `pip install -r requirements.txt`, `scripts/rodar_testes.sh`) e job `promover` (só se os testes passarem): mescla o COMMIT TESTADO da dev na main, mantém SEMPRE o `render.yaml` da main, aborta sem publicar se houver conflito em outro arquivo, e dá push na main - o Render publica o media-prod sozinho. Sem mudança a promover, não faz nada. Roda só a partir da dev. Fila única (`concurrency`).
- `scripts/rodar_testes.sh`: cada `test_*.py` com SQLite novo + seed, em paralelo (PARALELO=4 padrão); mostra o final do log dos que falham. Validado localmente: 112/112; a lógica de promoção foi simulada num repositório local (render.yaml em conflito é ignorado; conflito em código aborta; nada a promover sai limpo).
- IMPORTANTE: o botão só aparece em Actions depois que este arquivo estiver na MAIN (workflow_dispatch lê o arquivo da branch padrão) - a primeira promoção é manual (PR). Se a main tiver proteção de branch exigindo PR, o push falha: criar o segredo `PROMOCAO_TOKEN` (token com permissão de push na main).
- O antigo `abrir_pr_promocao.yml` continua existindo (abre o PR, não publica).

## NFS-e: já existiu emissão direta (descoberta 2026-10-27)

O Silvan lembrou certo: em agosto/2026 o sistema tinha `app/nfse_nacional.py` (DPS XML + assinatura XML-DSig com signxml + envio mTLS ao ADN/SEFIN Nacional, 540 linhas), usada para NFS-e do exame ao paciente; saiu junto com o controle financeiro em `75b405f6` ("remover controle financeiro", 2026-08-15). Recuperar: `git show 75b405f6^:app/nfse_nacional.py`. O próprio módulo avisa que parte dos campos era inferência (nunca validado no ADN real). Quando a NFS-e da licença sair do standby: reaproveitar esse módulo com o emitente da plataforma (certificado em `plataforma_config.nfse_cert_*`) em vez do Focus. `requirements.txt` ainda lista signxml/lxml/reportlab por causa disso.

## Atualizar um preparo com PDF novo (2026-11-06)

Pergunta do Silvan: e se o médico atualizar o preparo e quiser importar o PDF atualizado? Antes: na edição não havia como (só criando modelo novo). Aceita a sugestão:
- Tela de EDITAR ganhou "Importar preparo atualizado (PDF)" (o modal de importação agora existe também na edição e manda `modelo_id`). A extração (mesma cadeia de IA) preenche o formulário sobrescrevendo o que está na tela, com o banner "Atualizando o preparo - revise e salve" e a lista do que muda (`app/preparo_atualizacao.py:resumo_mudancas`: instruções, nome e itens novos/removidos por seção). Nada é salvo antes do Salvar; "Cancelar a atualização" volta à edição.
- Ao salvar com o PDF novo (`atualizar_pdf=1` + `usar_pdf_importado`): o PDF atual vai para `preparo_pdfs_anteriores` (model `PreparoPdfAnterior`, com data e quem substituiu), o novo assume e as imagens das páginas são refeitas. Exames e agendamentos continuam no mesmo preparo; o paciente vê o conteúdo novo ao abrir o link; NINGUÉM é avisado (decisão do Silvan). "Versões anteriores do PDF" na edição, com download (`preparo_modelos_pdf_anterior`). Um PDF importado e abandonado NÃO substitui nada numa edição comum (só com o flag `atualizar_pdf`).
- Malu conhece o fluxo. Teste: `test_preparo_atualizar_pdf.py`. PENDENTE DE TESTE (Silvan): editar um preparo com PDF, importar um PDF novo, conferir a lista do que mudou, salvar e abrir o link do paciente.

## Contador de acessos (2026-11-06)

Pedido do Silvan: contador de acessos ao site/sistema.
- `app/acessos.py` (hook `after_request`): conta por dia e área - `site` (início, login, cadastro, termos), `equipe` (médicos/secretárias logados), `paciente` (portal) e `link_preparo` (link do WhatsApp) - VISITAS (páginas abertas) e VISITANTES (pessoas diferentes no dia). Tabelas `acessos_dia` (totais, ficam) e `acessos_visitantes_dia` (hash com sal diário, apagado após 2 dias; criadas pelo `create_all`).
- Privacidade (LGPD): nenhum IP nem dado pessoal; logado conta por id de usuário (hash), anônimo por IP+navegador (hash). Não contam: robôs (Google, pré-visualização do WhatsApp, monitores), arquivos estáticos, POST/AJAX, webhooks, o DONO e as telas /dono. Falha ao contar nunca derruba a página.
- Tela `/dono/acessos` (menu "Acessos"): cartões (hoje, 7 e 30 dias por área) e tabela dia a dia dos últimos 30 dias. A contagem começa quando a feature entra no ar. "Apagar todos os dados" também zera.
- Investigar picos SEM IP (2026-11-06; o Silvan viu 195 visitas/35 visitantes num dia e perguntou pelo IP de origem - decisão: só a opção 1): tabela `acessos_detalhe_dia` (dia, área, página sem token, tipo de navegador: Celular / Computador / Programa/script / Sem identificação; guardada 35 dias) e seção "Detalhe de <dia>" em `/dono/acessos` com páginas mais abertas e % por tipo de navegador, com seletor dos últimos 7 dias. Rastrear IP continua NÃO implementado (iria exigir log temporário no Render + atualizar a política de privacidade). 404s de scanners não entram (só página HTML 200).
- Aparelhos (2026-11-06, pedido do Silvan: "identificação genérica do computador/celular, para saber se vários aparelhos diferentes acessaram"): cookie `mid` (8 hex aleatórios, HttpOnly, SameSite=Lax, 90 dias) + tabela `acessos_dispositivos_dia` (dia, código, tipo, visitas, primeiro/último horário, novo no dia; guardada 90 dias). Em `/dono/acessos` > Detalhe: "Aparelhos diferentes neste dia" (total, por tipo, novos, com 1 visita só) e lista "Dispositivo XXXXXXXX". Robôs não guardam cookie: aparecem como vários aparelhos NOVOS com 1 visita. Sem IP. ATENÇÃO LGPD: é um identificador persistente no navegador - recomendado citar na política de privacidade e/ou aviso de cookies (não alterei o texto legal).
- Se o Silvan quiser citar na política de privacidade (`site/privacidade.html`): "contamos acessos de forma anônima, sem guardar IP". Teste: `test_acessos.py`.

## Importar meu FAQ (2026-11-10)
- Botão "Importar meu FAQ" no Meu FAQ: planilha .xlsx/.csv (Pergunta e Resposta; o exame é escolhido na janela, obrigatório para médico; modelo para baixar). `app/faq_importacao.py` lê; rotas `faq_importar` (conferência, nada grava), `faq_importar_confirmar` (grava), `faq_importar_modelo`.
- Regras: exame casado pelo nome entre os do médico (ou "exame padrão" da janela); médico exige exame; duplicadas ignoradas; `contem_dado_pessoal` barra; máx. 500 linhas / 2 MB; marcadores [data do exame] viram {..} via `de_leitura`; grava `respondido_por`.
- "Baixar planilha padrão" (modelo .xlsx só com Pergunta e Resposta) é botão na lista do Meu FAQ e dentro da janela de importação.
- Teste: `test_faq_importar.py`. Malu atualizada (`app/ajuda_app.py`).

## Programa de testadores (2026-11-10)
- Dono liga em /dono ("Programa de testadores"): vagas (padrão 10) e dias grátis (padrão 30). Ligado, `/cadastro` mostra faixa com vagas restantes, marca `Usuario.tester=True` e, para médico, `licenca_vencimento = hoje + dias`. Vagas esgotadas: `/cadastro` mostra `auth/cadastro_esgotado.html` e nada é criado (reconferido na hora de gravar). Passado o período, segue a licença normal.
- Conta todas as pessoas que se cadastram por /cadastro no modo (médico e secretária). Contas anteriores e convites de equipe não contam.
- Colunas novas: plataforma_config.tester_ativo/tester_vagas/tester_dias e usuarios.tester (migrar_banco). Código: `app/tester.py`, rota `dono.configuracoes_tester`. Teste: `test_cadastro_tester.py`. Suíte: 116/116.

## Contador de acessos: só conta quem parece gente (2026-11-11)
- Problema: o dono viu 10 "aparelhos" no dia, quase todos computador, 1 visita só, em horários de madrugada (00:49 x3, 03:50 x2): robôs de varredura/pré-visualização com navegador comum, que o filtro por nome do navegador não pega.
- Agora a página só é contada quando o navegador avisa (POST `/_a`, script `app/templates/_contador.html`, incluído em base.html, base_publico.html e preparo_publico.html) depois de 2 s visível e com algum gesto (toque, rolagem, tecla, mouse). `app/acessos.registrar(caminho, ...)`. Sem IP, como antes. O cookie `mid` passa a ser gravado nessa resposta.
- Efeito: os números antigos (até 10/11) incluem robôs e não são comparáveis; quem desliga JavaScript não é contado. Teste: `test_acessos.py` (+ conferido em navegador real). Suíte: 116/116.
- Botão "Limpar logs de acesso" em /dono/acessos (rota `dono.acessos_limpar`, pede confirmação): apaga as 4 tabelas do contador para medir a partir de zero. Coberto em `test_acessos.py`.
- Visita = um acesso (pedido do Silvan, 2026-11-11): navegar/usar funções não soma. Uma visita por área a cada 30 min de uso, via cookie de sessão `ms` (só letras das áreas abertas, renovado a cada aviso). Visitantes (únicos no dia) iguais. Aparelhos: visitas = sessões. "Páginas mais abertas" virou "Páginas de entrada". Teste: `test_acessos.py`.

## Aviso de pergunta nova ao médico (2026-11-16)
- Relato: pergunta de paciente de teste (WhatsApp) ficou pendente no painel, mas o médico não recebeu aviso.
- Causa provável: `notificar_equipe_nova_pergunta` só fazia push (exige "Ativar notificações" no aparelho) e WhatsApp em TEXTO LIVRE, que a Meta só entrega dentro de 24h da última mensagem do médico. Os outros avisos (ex.: "Boa notícia, ... preparo cadastrado") chegam porque têm template aprovado.
- Correção: (1) notificação no sininho para cada médico avisado (`Notificacao` tipo `pergunta_nova`, leva à Aprovação rápida), independente de push e de janela; (2) WhatsApp tenta o template `WHATSAPP_META_TEMPLATE_MEDICO_NOVA_PERGUNTA` (4 variáveis: médico, paciente, pergunta, link) e cai no texto livre se não houver. Ação do Silvan: criar/aprovar o template na Meta e pôr a variável no Render (dev e prod). Corpo que a Meta aceita (o curto foi recusado: variáveis demais e variável no fim): Olá, {{1}}! Você recebeu uma nova pergunta de paciente no MedIA. Paciente: {{2}}. Pergunta: {{3}}. Para revisar e responder, acesse o link a seguir: {{4}} Esta é uma notificação automática do MedIA.
- Teste: `test_aviso_nova_pergunta.py`.

## Preencher paciente por print (2026-12-02)
- Botão "Preencher por print" na janela Novo paciente e no formulário de página inteira (`medico/_preencher_por_print.html`): cola (Ctrl+V) ou escolhe a imagem da tela de outro sistema; `POST /equipe/pacientes/novo/print` (`pacientes_novo_print`) devolve nome, CPF, nascimento e telefone para PREENCHER o formulário (nada é gravado; a imagem não é guardada nem logada). Na janela, depois de preencher roda o "Continuar" (CPF já cadastrado etc.).
- `app/ia_print_paciente.py`: prompt "nunca chuta" (null quando ilegível, não confundir RG/CNS com CPF), leitura por Gemini/Claude/ChatGPT com imagem, ponto de modelo `print_paciente` (padrão Gemini, o dono troca em /dono, grupo "Ajuda e aprendizado"), cai nos outros provedores se falhar. Validação por regra fixa (dígito do CPF, data plausível, telefone completo) gera avisos. Vários pacientes no print: usa o primeiro e avisa. Custo registrado como `print_paciente` (monitor de custo). Limites: PNG/JPEG/WebP até 6 MB.
- LGPD: o print vai ao provedor de IA; vale constar na política de privacidade. Próximo: agenda por print (paciente, exame, data e hora).
- Teste: `test_print_paciente.py` (+ conferido em navegador real com IA simulada). Malu atualizada.

## Agendamento: Preencher por print (2026-12-04)
Pedido do Silvan: igual ao print do paciente, mas para a agenda do outro sistema.
- Botão "Preencher por print" no alto da janela "Agendar exame" (`medico/_agenda_por_print.html`, incluído em `medico_agenda_pessoal.html`). Cola (Ctrl+V) ou escolhe a imagem; `POST /equipe/agenda/novo/print` (`agenda_novo_print`).
- `app/ia_print_agenda.py`: prompt (a IA só LÊ: paciente, cpf, exame, data, hora, médico; null se ilegível; ano ausente não é completado) e `casar_agendamento` (REGRA FIXA, sem IA): paciente por CPF ou nome idêntico e único (sem acento/caixa); exame por nome idêntico, ou parecido mas único (com aviso "confira"); médico (secretária) só por nome idêntico; data DD/MM/AAAA completa + hora. O que não casa fica em branco com aviso (ex.: paciente não cadastrado -> cadastrar por "Preencher por print" em Pacientes). Nunca escolhe "o mais parecido" em silêncio.
- A lista de pacientes/exames do MedIA NÃO vai para a IA, só a imagem (que não é guardada). Nada é gravado: a janela abre preenchida para conferência. Print com vários agendamentos: lista (até 30) para escolher qual preencher.
- Reaproveita o leitor de imagem: `ia_print_paciente.ler_json_do_print(..., ponto=)` (+ `_chamar_com_imagem` aceita prompt). Novo ponto de IA `print_agenda` (padrão Gemini, configurável em /dono, grupo "Ajuda e aprendizado"); custo registrado como `print_agenda`.
- Testes: `test_print_agenda.py` (regras de casamento + rota). Malu atualizada.

## Pacientes: Importar vários (planilha ou print de lista) (2026-12-04)
Pedido do Silvan, após testar o print com mais de um paciente.
- Botão "Importar vários" na lista de Pacientes (janela com 2 formulários). `app/pacientes_importacao.py`: `ler_planilha` (xlsx/csv, até 500 linhas/2 MB; colunas Nome, CPF, Telefone, Data de nascimento com apelidos; data do Excel vira DD/MM/AAAA; CPF numérico sem zero é completado a 11 dígitos e validado pelo dígito) e `modelo_xlsx`.
- Rotas (`routes_medico.py`, perm_pacientes): `pacientes_importar_modelo`, `pacientes_importar_planilha`, `pacientes_importar_print` (IA lê a LISTA; reaproveita `ler_pacientes_do_print`, custo `print_paciente`; máx. 40 linhas), `pacientes_importar_confirmar`.
- Tela única de conferência (`pacientes_importar_conferir.html`) SEM estado em sessão: cada linha é editável e vai no POST; `_validar_linhas_pacientes` aplica as mesmas regras do cadastro individual (nome, CPF válido, telefone completo, nascimento, CPF repetido na lista, já é da empresa, já existe em outra clínica -> usar "Importar para este grupo", telefone+nascimento repetido). Confirmar revalida, grava só as válidas e devolve as com problema para correção.
- NÃO envia boas-vindas por WhatsApp aos importados (custo/surpresa; o cadastro individual continua enviando). Não associa pacientes de outra clínica em massa (decisão consciente: segue o fluxo individual).
- Teste: `test_pacientes_importar.py`. Malu atualizada.

## Agendamentos: Importar vários (planilha ou print de agenda) (2026-12-04)
Pedido do Silvan: mesmo modelo da importação de pacientes.
- Botão "Importar vários" na Agenda de Exames (janela com planilha e print). `app/agendamentos_importacao.py`: `ler_planilha` (colunas Paciente ou CPF, Exame, Data, Hora; opcionais Médico e Observações; aceita célula de data/hora do Excel; até 500 linhas) e `modelo_xlsx`.
- Rotas (`routes_medico.py`): `agendamentos_importar_modelo/_planilha/_print/_confirmar`; print usa `ia_print_agenda` (ponto `print_agenda`, máx. 40). `_contexto_agendamento()` (pacientes/exames/médicos do escopo) é compartilhado com o "Preencher por print" da janela Agendar exame.
- Tela de conferência editável SEM estado em sessão (`agendamentos_importar_conferir.html`): texto de paciente/exame, médico (select para secretária), data e hora. `_validar_linhas_agendamentos` reaproveita `casar_agendamento` (paciente por CPF/nome idêntico; exame idêntico ou parecido único com aviso; nunca chuta) e acrescenta: data/hora que já passou, médico obrigatório (único que atende o exame é escolhido sozinho), médico que não atende o exame, conflito de horário com a agenda E dentro da própria lista. Confirmar revalida, grava as válidas e devolve as com problema.
- NÃO envia o aviso "agendamento criado" por WhatsApp aos pacientes importados (mesma decisão da importação de pacientes). Paciente e exame precisam já existir (importar pacientes antes).
- Mensagens de `casar_agendamento` ficaram neutras ("não informado") para servir a planilha e o print. Teste: `test_agendamentos_importar.py`.

## Boas-vindas do paciente desativada (2026-12-23)
Pedido do Silvan: a mensagem "Olá, X! Este é o WhatsApp da MedIA — Salve este número..." (template `WHATSAPP_META_TEMPLATE_BOAS_VINDAS`) confundia o paciente, que logo em seguida recebe o aviso de agendamento (esse sim pede o CPF). `enviar_boas_vindas_whatsapp` agora retorna sem enviar quando não há `aviso_extra` (paciente). A do MÉDICO no cadastro (com `aviso_extra`) continua. Religar o paciente sem código: variável de ambiente `WHATSAPP_BOAS_VINDAS_PACIENTE=1`. O template na Meta não precisa ser mexido. Teste: `test_boas_vindas_paciente_desativada.py`.

## Cadastro: CRM (UF) e Telefone subiram para "Seus dados" (2026-12-23)
Pedido do Silvan: são dados de cadastro e estavam abaixo do bloco "Dados para a nota fiscal". Em `auth/cadastro.html` a ordem agora é: nome, CPF, papel, CRM (número), CRM (UF), data de nascimento, telefone, e-mail, senha e, por último, "Dados para a nota fiscal da licença" (só médico). Nenhum nome de campo mudou (só a posição), então o POST e os testes seguem iguais.

## Cadastro: dados da nota fiscal saíram (2026-12-23)
Pedido do Silvan: os dados fiscais (CNPJ, razão social, endereço) ficam só em "Meus dados". Removido o bloco de `auth/cadastro.html` (e o JS que o exibia) e a chamada `aplicar_dados_fiscais` do cadastro do médico em `routes_auth.py`. Em "Meus dados" nada mudou. Os dois ajustes de hoje (CRM UF/telefone para cima; fiscais fora) valem juntos.

## Aviso de agendamento criado: nome do médico (2026-12-23)
Pedido do Silvan. O template `WHATSAPP_META_TEMPLATE_AGENDAMENTO_CRIADO` NÃO foi mexido (nada de reaprovar na Meta): o nome entra na variável `{{3}}`, logo após a data/hora: "...foi agendado para 25/12/2026 às 08:00 com Dr(a). Fulano. Para começar a tirar dúvidas, digite o seu CPF. Salve este número...". Tratamento "Dr(a)." porque não há gênero no cadastro (não repete se o nome já começa com Dr/Dra). Sem médico no agendamento, o texto fica como antes. Teste: `test_agendamento_criado_medico.py`.

## Redução de custo do Render: banco de produção recriado (23/12/2026)

Fatura mostrava ~US$ 37/mês (banco de produção Basic-1gb + disco de 15 GB, e o `media-dev-db` pago). Métricas do `media-prod-db` mostraram uso mínimo (memória ~10% de 1 GB, CPU ~0%, tabelas < 12 MB). O banco foi recriado menor **por restauração (Point-in-Time Recovery)**, sem perder dados: `media-prod-db-2`, plano `0.1c-256mb`, disco de 1 GB, PostgreSQL 18, Oregon (~US$ 6,30/mês). O `media-prod` passou a usar a nova `DATABASE_URL` (editada no painel) e o `media-prod-db` antigo foi excluído (backup `.dir.tar.gz` guardado pelo Silvan). Painel `/dono` confirmou os dados restaurados.

**`render.yaml` da `main`** (commit `fd444bb`): `DATABASE_URL` agora é `sync: false` (gerenciada no painel) e o bloco `databases:` foi removido, para o Blueprint não recriar um banco de 1 GB. **Atenção:** nunca voltar a `fromDatabase: media-prod-db`. O `render.yaml` da `dev` não mudou (o `media-dev-db` continua no Blueprint da dev; ~US$ 6/mês, a decidir se suspende o media-dev).

## Correção: conta do dono em banco vazio (23/12/2026)

Ao apontar o `media-dev` para um banco novo e vazio (Postgres free), o deploy falhou em `migrar_banco.py`: `NotNullViolation` em `usuarios.confiar_ia_fora_do_preparo`. O INSERT que recria `dono@plataforma.com` não preenchia duas colunas NOT NULL com default só em Python (`confiar_ia_fora_do_preparo` e `tester`), que em banco novo (`db.create_all`) não têm default no banco. Corrigido o INSERT (ambas `FALSE`); verificado com o mesmo INSERT contra o schema do `create_all`. Isso também afetaria um banco de produção vazio, então vale a regra do comentário do próprio INSERT: toda coluna NOT NULL nova em `Usuario` precisa entrar nesse INSERT.

## media-dev no Postgres free + render.yaml da dev corrigido (23/12/2026)

O `media-dev-db` (pago, ~US$ 6/mês) foi substituído por `media-dev-db-free` (Postgres free, PostgreSQL 18, Oregon, **expira em 22/01/2027**). O Render não permite rebaixar um banco pago para free ("Paid plans cannot be downgraded to free"), então: criado o banco free, `DATABASE_URL` do `media-dev` trocada no painel e dados do dev restaurados com `pg_restore --clean --if-exists --no-owner --no-acl` a partir de um export do banco antigo. **Repetir todo mês** (criar outro free, restaurar o último export, trocar a `DATABASE_URL`); guardar o arquivo `Dev_...dir.tar.gz`.

Blueprints no Render: `media` (branch dev, Synced) e `media-prod` (branch main, Failed sync), ambos sem sincronizar há ~3 meses (sync automático parece desligado). O `render.yaml` da `dev` era, por engano, uma cópia do da produção; agora descreve só o `media-dev` (free, `DATABASE_URL` com `sync: false`, sem bloco `databases`). O arquivo nunca é promovido para a main (a Action mantém o da main).

## Nomes finais dos bancos no Render (23/12/2026)

Depois da migração, os bancos foram renomeados no painel (o host `dpg-...` não muda, então a `DATABASE_URL` continua valendo): `media-prod-db-2` -> **`media-prod-db`** (produção, 256 MB, 1 GB de disco) e `media-dev-db-free` -> **`media-dev-db`** (dev, Postgres free, expira em 22/01/2027). Onde as seções acima citam `media-prod-db-2` e `media-dev-db-free`, leia os nomes novos. O `media-prod-db` antigo (1 GB / 15 GB) e o `media-dev-db` pago foram excluídos. Nenhum dos dois é declarado nos `render.yaml` (bancos criados fora do Blueprint).

## Página de apresentação renovada (23/12/2026)

`app/templates/site/inicio.html` (o que `media.med.br` mostra sem login): decidido **não** criar página separada na Vercel por enquanto (custo igual, ganho pequeno sem tráfego de anúncio; só vale com pico relevante de visitas). Mudanças: (1) título abre com a dor ("Exame cancelado por preparo mal feito?..."); (2) nova seção "Menos digitação no dia a dia" (importar vários pacientes/agendamentos por planilha ou print com conferência, agenda sem chute, PDF do preparo) com prints reais do app em dados fictícios (`app/static/img/site/importar-*.png`, tirados do ambiente local com seed); (3) seção da Malu; (5) vídeo condicional: aparece só se existir `app/static/video/anuncio.mp4` (o vídeo do anúncio original se perdeu na troca de container; basta o Silvan colocar o arquivo nesse caminho e publicar; vertical, ~70 s). `index()` em `app/__init__.py` passa `tem_video`. Teste: `test_pagina_inicial.py`. Os números "mais de 60 tipos de exame" foram conferidos na base (66 exames). Sem SEO, sem "único", sem concorrentes, sem promessa de nota fiscal.

## Área do dono: pacientes por médico (31/12/2026)

Nova coluna **Pacientes** na lista de usuários do painel do dono (`/dono/`, aba de usuários) e na tela `/dono/usuarios`, só para médicos (secretária mostra "-"). Dois números por médico (`_pacientes_por_medico` em `app/routes_dono.py`, tudo em GROUP BY no banco): (1) **cadastrados** = pacientes do escopo do médico, mesma regra de `_filtro_pacientes_da_empresa` (os do(s) grupo(s) dele via `GrupoPaciente`, distintos; conta solo = `Paciente.cadastrado_por_id`); num grupo com vários médicos o número é igual para todos, porque o cadastro é compartilhado; (2) **com agendamento** = pacientes distintos com algum agendamento marcado com aquele médico. Teste: `test_dono_pacientes_por_medico.py`.

## BACKLOG (Silvan) - combinado para fazer depois

- [x] **REGRA DO SILVAN (2026-10-23): a IA NUNCA pode chutar - medicamento, exame, alimento ou qualquer outra coisa. Só responde o que tem certeza; quando não tiver, diz que não sabe/não reconheceu e a pergunta vai para o médico.** Aplicar no PROMPT_SISTEMA (e conferir o validador e a regra de "conhecimento geral": conhecimento geral só vale para orientação amplamente estabelecida, nunca para identificar um nome que a IA não reconhece). Caso que originou: **IAs: medicamento que não reconhecem não pode ser "chutado"** (2026-10-23). Caso: "Preciso parar o Poviztra?" (semaglutida, mesma classe do Ozempic, cadastrado no preparo) - Claude e ChatGPT responderam que era varfarina/anticoagulante. Causas prováveis: nome comercial recente que as IAs não conhecem + instrução de identificar medicamento pela marca; e/ou o histórico da conversa (pergunta anterior sobre varfarina). Ajuste combinado no `PROMPT_SISTEMA` (`app/ia_preparo.py`): (1) nome de medicamento não reconhecido com certeza -> não afirmar o que é nem associar a outro; dizer que não identificou e pedir o nome/princípio ativo, com revisão obrigatória do médico (mesmo caminho de MEDICAMENTO_NAO_CADASTRADO_REVISAR); (2) o histórico serve só para entender perguntas curtas de continuação ("e frita?"), nunca para deduzir o que é um produto com nome diferente. - FEITO 2026-10-23 (ver seção "A IA nunca chuta + lista da ANVISA nas respostas").
- [x] **Usar a lista da ANVISA nas respostas das IAs**: achar na pergunta nomes de medicamentos da tabela `medicamentos_anvisa` (só palavras com 5+ letras que não sejam palavras do português - dicionário do projeto) e mandar às IAs "Medicamentos citados (lista oficial da ANVISA): Poviztra = semaglutida". Junto com o item acima (não chutar o que não estiver na lista). - FEITO 2026-10-23 (ver seção "A IA nunca chuta + lista da ANVISA nas respostas").
- [ ] Remarcar/desmarcar pelo WhatsApp (talvez com menu) - Silvan vai definir depois.
- [ ] Aviso ao paciente no WhatsApp ao remarcar/cancelar exame - precisa de modelos novos aprovados na Meta (exame_remarcado, exame_cancelado).

## PENDENTE DE TESTE (Silvan) - lembrete, por tela

Itens já implementados e enviados que o Silvan ainda vai testar no ambiente real (dev e, depois, produção). Detalhes nas seções acima.

**Site / Criar conta** - VALIDADO pelo Silvan em 2026-10-21
- [x] "Criar conta" abre primeiro a escolha Google / E-mail e senha; "Escolher outra forma de entrar" volta para a escolha
- [x] E-mail e senha: formulário sem endereço; CPF como "(será seu login)"
- [x] Google: formulário sem senha, campo "CPF" com a explicação; "Cadastrar sem o Google" leva ao formulário com senha
- [x] Sem o aviso de "Meus Locais de Atendimento"

**Meus dados (equipe)** - VALIDADO pelo Silvan em 2026-10-21
- [x] Sem endereço

**Pacientes (lista)** - VALIDADO pelo Silvan em 2026-10-21
- [x] Telefone com máscara; coluna "Telefone" (não mais "Telefone (login)") - validado 2026-10-21
- "Novo paciente" (janela):
  - [x] CPF novo: pede nome, telefone e nascimento e cadastra - validado 2026-10-21
  - [x] CPF já existente no MedIA: oferece "Importar para este grupo" - validado 2026-10-21
  - [x] CPF que já é paciente do grupo: avisa - validado 2026-10-21
  - [x] CPF inválido: avisa - validado 2026-10-21
  - [x] Sem e-mail, endereço e contato de emergência - validado 2026-10-21
- [x] "Editar" (janela): nome, CPF, telefone e observações; CPF inválido ou de outro paciente é recusado; aviso de não registrar dados de saúde - validado 2026-10-21
- [x] "Todos os agendamentos" (janela): passados e futuros, só deste grupo - validado 2026-10-21

**Agenda de Exames (tela única)** - VALIDADO pelo Silvan em 2026-10-21
- [x] Menu "Agenda de Exames" (sem "Agendar exame"); médico vê só os exames dele, secretária vê os de todos os médicos do grupo (com filtro) - validado 2026-10-21
- [x] Calendário: Mês, Semana, Dia e Lista (no celular, Lista); cor por médico; clicar no exame abre os detalhes com Atendimento, Resultado e Encerrar; clicar num dia vazio abre "Agendar exame" com a data - validado 2026-10-21
- [x] Botão "Agendar exame" (janela): o médico é filtrado pelo exame escolhido; sem os campos de acompanhante - validado 2026-10-21
- [x] Dois exames do mesmo médico no mesmo horário (ou sobrepostos pela duração): recusado com o aviso; outro médico no mesmo horário: aceito - validado 2026-10-21
- [x] Janela do exame: "Remarcar para" muda data e hora; horário ocupado é recusado com o aviso DENTRO da janela (pela duração: mostra a previsão de término); "Cancelar exame" apaga; os dois somem em exame encerrado - validado 2026-10-21

**Exames & preparo (modelo de preparo / cadastro de exame)** - VALIDADO pelo Silvan em 2026-10-21
- [x] Médico não salva sem "Sua especialidade"; com ela, aparece em "Meus dados" - validado 2026-10-21
- [x] Sem a caixa "Precisa de acompanhante" - validado 2026-10-21

**Médicos por preparo** - VALIDADO pelo Silvan em 2026-10-21
- [x] Menu "Médicos por preparo": lista os preparos com o médico principal - validado 2026-10-21
- [x] Associar um médico pela janela: ele passa a ver e editar o preparo e a atender (agendar) o exame - validado 2026-10-21
- [x] Desmarcar: ele deixa de ver o preparo; o principal não sai - validado 2026-10-21
- [x] Permissão "Associar médicos aos exames": sem ela, o menu "Médicos por preparo" some; marcar/desmarcar na tela de permissões da equipe (Ver membros / Convidar > Permissões) - validado 2026-10-21

**Meu FAQ** - VALIDADO pelo Silvan em 2026-10-21
- [x] "Adicionar manualmente" (janela) salva; com erro, reabre com o motivo - validado 2026-10-21

**Grupos de trabalho** - VALIDADO pelo Silvan em 2026-10-21
- [x] O menu abre "Meus grupos" mesmo com um grupo só - validado 2026-10-21
- [x] O grupo do topo aparece como "Selecionado" na lista; com 2+ grupos, "Selecionar" troca o grupo do topo e das telas - validado 2026-10-21
- [x] "Dados do grupo" abre numa janela: só o nome; salvar volta para "Meus grupos" - validado 2026-10-21
- [x] "Criar novo grupo"; "Ver membros / Convidar" abre numa janela com a tela de membros dentro (buscar por CPF, criar conta, permissões, remover); ao fechar, a contagem de membros atualiza - validado 2026-10-21
- [x] "Excluir": grupo vazio é excluído; grupo com dados mostra o que tem e não apaga - validado 2026-10-21
- [x] Permissões: sem "Gerenciar filiais"; "Editar dados do grupo" - validado 2026-10-21

**Área do paciente (autocadastro e Meus dados)** - VALIDADO pelo Silvan em 2026-10-21
- [x] Sem e-mail, endereço e contato de emergência - validado 2026-10-21

**WhatsApp** - VALIDADO pelo Silvan em 2026-10-21
- [x] Identificação com a data de nascimento só em números (ex.: 16111983) - validado 2026-10-21 (no print do Silvan)
- [ ] Lista de exames, "Exame em foco" e "Você também tem agendado" mostram data e horário
- [x] Paciente sem exame em preparo: avisa uma vez e a próxima mensagem volta a pedir o CPF (dá para mandar outro CPF) - antes entrava em loop - validado 2026-10-21

**Painel do dono** - VALIDADO pelo Silvan em 2026-10-21
- [x] Menu lateral: "Configurações", "Usuários", "Grupos" e "Custo de IA" abrem a aba certa - validado 2026-10-21
- [x] Anúncios: sem popup (só no sino); com popup (abre ao entrar, só fecha no "Entendi", também no celular e com médico de mais de um grupo) - validado 2026-10-21

**Site público** - VALIDADO pelo Silvan em 2026-10-21
- [x] /privacidade com a lista nova de dados - validado 2026-10-21

**Preparo do paciente (link do WhatsApp)**
- [ ] Linha do tempo: cada data aparece uma vez com os itens do dia embaixo (horário "às HH:MM" uma vez por horário); PDF igual

**Portal de atendimento**
- [ ] Pergunta sobre alimento/medicamento (ex.: "posso comer amendoim?", "Posso ir de carro?") chama as 2 IAs: o rascunho mostra a resposta de cada IA (não aparece mais "Automática (preparo cadastrado)" em perguntas novas). WhatsApp, chat do paciente e Testar IA

**FAQ (WhatsApp)**
- [ ] Pergunta com erro de digitação (ex.: "Posso ir de carrp?"), depois de aprovada, entra no Meu FAQ corrigida ("Posso ir de carro?"); a mesma pergunta escrita certa ou com outro erro recebe a resposta aprovada na hora

**Portal de atendimento (janela da pergunta)**
- [ ] Mostra a pergunta do paciente e, embaixo, "Pergunta corrigida pela IA" (quando houve correção)
- [ ] Mostra as 2 IAs: a que respondeu com a sugestão e a que não respondeu com o motivo (não soube / erro / não configurada)
- [ ] A resposta que chega ao paciente cita a pergunta corrigida; as IAs respondem à pergunta corrigida
- [ ] "Apagar pergunta" (com confirmação) tira a pergunta da fila sem responder ao paciente nem gravar no FAQ; também em Perguntas pendentes
- [ ] Botão "Usar" ao lado de cada sugestão (Claude, ChatGPT, FAQ do MedIA) copia o texto para o rascunho final; também em Perguntas pendentes
- [ ] "Salvar no Meu FAQ" (marcado por padrão): desmarcado, o paciente recebe a resposta mas ela não aparece no Meu FAQ
- [ ] "Que horas tenho que chegar na clínica?" (fora do preparo): as IAs respondem com orientação geral, com o aviso "conhecimento geral" na janela; vai para o médico mesmo com a aprovação automática desligada (antes disso, conferir que o WhatsApp não responde mais "Este chat é só para dúvidas sobre o preparo" para essa pergunta)

**Respostas com dados do paciente (marcadores)**
- [ ] Perguntas como "Que horas tenho que chegar?" ou "Quando suspendo o Xarelto?": a janela mostra sugestões e rascunho já com as datas do paciente (sem chaves {}), com a nota de que as datas são ajustadas para cada paciente
- [ ] Meu FAQ mostra essas respostas com [data do exame], [horário do exame], [3 dias antes do exame]; editar mantendo esse formato funciona
- [ ] Depois de aprovada, o paciente recebe com as datas dele; Meu FAQ guarda com os marcadores; outro paciente com a mesma pergunta recebe as datas DELE

**Telas de FAQ (filtros)**
- [ ] FAQ do MedIA: o filtro de exame só mostra exames com itens; a busca por texto livre (ex.: "dirigir") filtra os itens
- [ ] Meu FAQ: filtro pelos seus exames (só os que têm item) e busca por texto livre (ex.: "cafe" acha "café")

**FAQ do MedIA (aprendizado)**
- [ ] Responder/aprovar como médico (com "Salvar no Meu FAQ" marcado) cria um item novo no FAQ do MedIA (não revisado, autor = médico), mesmo existindo pergunta parecida; responder de novo exatamente igual não duplica

**Pedido de exclusão de conta**
- [ ] Meus dados (médico/secretária): "Solicitar exclusão da conta" pede o motivo; depois mostra o pedido aguardando e permite cancelar
- [ ] Painel do dono > Usuários: badge com a quantidade, lista com o motivo, "Excluir conta" (com sua senha) e "Descartar pedido"

**FAQ do MedIA sem a carga inicial**
- [ ] Depois do deploy: Painel do dono > FAQ do MedIA sem os itens da carga inicial (só os de médicos/dono); nas perguntas novas, a sugestão do FAQ do MedIA só aparece quando houver item vindo de médico

**Ajuda do app**
- [ ] Botão "Ajuda" (canto inferior direito) para médico/secretária: perguntar "como remarco um exame?" responde com o caminho certo; pergunta fora do manual oferece "Enviar para o suporte" (aparece em Mensagens do dono)
- [ ] Painel do dono > Configurações > "IA da ajuda do app" troca a IA; menu "Ajuda do app" lista as perguntas

**Medicamentos (ANVISA)**
- [x] Painel do dono > Medicamentos (ANVISA): importar o DADOS_ABERTOS_MEDICAMENTOS.csv; conferir o total e testar "Poviztra" - validado 2026-10-23 no media-dev: arquivo real importado (17.932 pares nome/princípio ativo), "Poviztra = semaglutida" (situação "Ativo", Novo Nordisk)
- [ ] Chat (WhatsApp ou portal): "Preciso parar o Poviztra?" -> as IAs tratam como semaglutida (não varfarina) e comparam com o preparo
- [ ] Chat: "Vou sentir dor no exame?" -> resposta direta, sem "Em geral"/"geralmente"
- [ ] Chat: "Preciso parar o Wegovy?" -> responde direto que deve ser suspenso 14 dias antes (como o Ozempic do preparo), sem "não está cadastrado"
- [ ] Chat: "Posso comer pepino?" -> as IAs reconhecem o pepino (sem "não reconheci"), respondem pela regra do preparo ou com orientação geral marcada, e o rascunho não manda confirmar com a secretaria
- [ ] Chat: perguntar por um nome inventado (ex.: "Posso tomar Zorvantex?") -> resposta "Não reconheci..." pedindo o nome da embalagem/princípio ativo, e vai para o médico mesmo com a aprovação automática desligada

**Preparo original (PDF)**
- [ ] Modelos de preparo > editar: anexar o PDF do preparo em "Preparo original (PDF)"; abrir o link do WhatsApp do paciente e conferir "Preparo do médico" primeiro e a linha do tempo embaixo
- [ ] Importar um PDF para criar um modelo novo: a revisão já vem com "Usar o PDF importado" marcado e, depois de salvar, o PDF aparece no modelo
- [ ] No celular: "Abrir o preparo (PDF)" abre o arquivo e "Baixar" baixa

**Versão em página do PDF**
- [ ] Anexar o PDF de um preparo real: aparece "Revise e aprove aqui"; em 1-2 min a página fica pronta; conferir a transcrição ao lado do PDF (avisos em vermelho), corrigir algo e aprovar
- [ ] Link do WhatsApp: tocar em "Linha do tempo" mostra só a linha do tempo e "Preparo do médico" só o preparo; o "Baixar PDF" do topo baixa o PDF da aba aberta
- [ ] Link do WhatsApp do paciente: com a página aprovada, "Preparo do médico" mostra o texto direto, com "Ver o PDF original" embaixo; "Tirar do ar" volta para o PDF
- [ ] Painel do dono > custo de IA: chamada "Página do PDF de preparo" registrada

**Modelos de IA novos**
- [ ] Perfis prontos (Essencial/Completo) no card Modelos das IAs: aplicar, Testar, e repetir as perguntas problemáticas com o Essencial (Haiku 5.5 nas respostas) comparando com o Completo
- [ ] Painel do dono > Configurações > "Modelos das IAs": conferir "Em uso agora" (se aparecer claude-sonnet-4-5, digitar claude-sonnet-5-5), escolher o ChatGPT (ex.: gpt-5.4-mini), Salvar e Testar; IA validadora = Claude
- [ ] Repetir no media-dev: Poviztra, Wegovy, pepino, "O exame dói", nome inventado; conferir no painel de custo os modelos novos e o custo por chamada

**Busca na internet**
- [ ] Painel do dono: ligar "Busca na internet quando a IA não reconhece um nome"; perguntar por um produto que as IAs não conhecem; a pergunta chega ao médico com o aviso azul "Pesquisa na internet" e as fontes; o nome aparece em "Nomes pesquisados" (confirmar/rejeitar); custo em Custo de IA

**Malu (ajuda do app)**
- [ ] Botão "Fale com a Malu" na barra do topo, ao lado do menu, destacado (pulsando até abrir a primeira vez); o chat abre num modal como os outros do app; perguntar "qual o seu nome?" e "como anexo o PDF do preparo?"

**Exames & preparo no celular**
- [ ] Logado como médico no celular: menu "Exames & preparo" abre a lista (sem a tela de aviso); "Novo modelo", "Importar de um PDF" e "Editar" funcionam; a lista cabe na tela

**Banco (depois do deploy em produção)**
- [ ] Conferir que foram apagados: endereço da equipe; e-mail, endereço e contato de emergência dos pacientes; acompanhante dos agendamentos
- [ ] Depois de validado: pedir a fase 2 (DROP COLUMN das colunas vazias)

## Como continuar

Ao colar este documento em uma nova sessão/conta, a nova conversa não terá acesso automático ao histórico desta sessão nem aos arquivos já abertos aqui — mas com este resumo é possível retomar o trabalho no mesmo ponto. Garanta que a nova sessão tenha acesso ao mesmo repositório Git (branch `dev`) e, se for usar a ponte com o computador, à mesma pasta local do projeto (`C:\app\media\src`).
