# Segurança de pagamentos — por que o fluxo legado foi aposentado

> **Escopo atual (decisão do projeto): moeda 100% virtual, sem dinheiro real.**
> Não há compra de saldo com PIX/cartão, não há saque para banco/PIX, não há
> conversão de moedas em reais e as moedas não têm valor monetário. Este
> documento **não** implementa cobrança real: ele registra por que o fluxo
> legado era inseguro e o que seria exigido, no mínimo, se um dia o projeto
> decidisse — com revisão jurídica e de produto — aceitar pagamento real.
> Enquanto isso não acontecer, nenhum comando deve gerar cobrança, QR Code de
> pagamento ou crédito a partir de um `payment_id` informado pelo usuário.

## 1. O que existia no legado (auditoria desta cópia)

Fluxo encontrado em `payments.py` + `bot_handlers.py` (somente leitura;
nenhuma chamada real foi feita nesta frente):

1. `/comprar_saldo <valor>` chamava `POST /v1/payments` (PIX) com
   `transaction_amount = float(amount)`, onde `amount` vinha direto do texto
   do usuário, e devolvia QR Code/`ticket_url` no chat (inclusive em grupo).
2. `/verificar_pagamento <payment_id>` fazia `GET /v1/payments/{id}` e, se
   `status == "approved"`, somava `int(float(transaction_amount))` ao saldo
   de **quem chamou o comando**.
3. `config.py` lia os tokens de variáveis de ambiente, mas com **valor
   literal de fallback no código-fonte** (token do Telegram e access token
   do provedor de pagamento). Os valores não são reproduzidos aqui.

## 2. Por que isso era inseguro

### 2.1 Crédito repetível (replay / duplo crédito) — falha crítica
O próprio código admitia não controlar “já creditado”
(`payments.py`: *“Aqui não mantemos controle de ‘já creditado’”*).
Consequência: o mesmo pagamento aprovado podia ser verificado N vezes e
creditava N vezes. Um único pagamento real gerava moedas infinitas.
Não havia tabela de pedidos, constraint de unicidade por `payment_id`,
ledger nem transação atômica — a persistência era um JSON sobrescrito
(`usuarios.json`), sem lock, o que também permite corrida entre créditos
simultâneos (lost update).

### 2.2 Pagamento não vinculado ao dono (roubo de crédito)
A criação não enviava `external_reference` nem gravava localmente
`payment_id → user_id/valor/status`. Na verificação, não se conferia
pagador, `external_reference`, moeda (`currency_id`), recebedor/coletor,
método nem data — só `status` e valor. Logo, qualquer pessoa que soubesse
o ID de um pagamento aprovado de outra pessoa podia creditá-lo para si.
O QR Code postado no grupo agravava: expunha a cobrança a terceiros.

### 2.3 Sem idempotência na criação
A requisição de criação não enviava `X-Idempotency-Key`. A documentação
oficial do Mercado Pago exige esse header justamente para repetir
solicitações com segurança sem criar pagamentos duplicados, recomendando
um valor único por solicitação (ex.: UUID v4). Sem ele, retry de rede,
timeout ou clique duplo pode gerar cobranças duplicadas — e o bot nem
saberia qual delas foi paga.

### 2.4 Preço definido pelo cliente e dinheiro em `float`
O valor cobrado era o número digitado pelo usuário (sem catálogo de
pacotes no servidor, sem mínimo/máximo aplicado nesse caminho — o
`MAX_RECHARGE_AMOUNT` da loja não era conferido em `payments.py`) e o
crédito convertia com `int(float(...))`, truncando centavos e usando
ponto flutuante para dinheiro. Preço tem de nascer no servidor, em
centavos inteiros/`Decimal`, a partir de um pedido previamente gravado.

### 2.5 Sem webhook e sem verificação de assinatura
Não havia endpoint de notificação: o crédito dependia de o usuário chamar
`/verificar_pagamento`, ou seja, o cliente disparava a própria liberação.
O desenho correto é o inverso: o provedor notifica via webhook HTTPS, o
servidor valida a assinatura secreta (`x-signature`, HMAC, com
`x-request-id` e `data.id`) e só então consulta o pagamento de
servidor-para-servidor para confirmar status/valor/referência. Assinatura
sozinha não basta: é preciso janela de tolerância de timestamp e
deduplicação de eventos para barrar replay (OWASP).

### 2.6 Segredos no código-fonte
Token com fallback literal em `config.py` significa que quem lê o
repositório (ou um zip, print ou backup dele) pode controlar o bot e/ou
operar a conta de pagamentos. A documentação oficial classifica o access
token como chave privada de backend, que nunca deve ser compartilhada nem
exposta. **Remover a linha não resolve**: segredo que já esteve em código
deve ser considerado comprometido — revogar/rotacionar no BotFather e no
painel do provedor, e limpar o histórico se o repositório foi compartilhado.
Nesta frente nenhum token foi copiado, exibido ou usado.

### 2.7 Outros problemas
- E-mail do pagador era placeholder (`<user_id>@example.com`), inviabilizando
  conciliação, antifraude, reembolso e contato com o comprador.
- Sem expiração explícita da cobrança, sem máquina de estados
  (pendente/aprovado/expirado/reembolsado/chargeback) e sem reversão de
  crédito em reembolso ou contestação — o saldo ficaria mesmo sem o dinheiro.
- Erros crus da API eram devolvidos ao chat (`Erro ao criar pagamento PIX:
  {err}`), vazando detalhe interno; não havia rate limit, auditoria
  (quem creditou, quando, por qual pagamento) nem alerta de divergência.
- `ShopService.recharge_balance` soma saldo sem contrapartida; se algum dia
  for exposto como comando, vira emissão gratuita de moeda. Recarga, se
  existir, é ato administrativo auditado — nunca autoatendimento.

### 2.8 Risco de produto/jurídico (não é parecer jurídico)
Vender moeda com dinheiro real, permitir ganhá-la/perdê-la em roubo,
sorteio e roleta e depois sacar em dinheiro mudaria a natureza do jogo
(aposta/prêmio, meios de pagamento, consumidor, tributos, idade mínima,
LGPD). É exatamente por isso que o escopo fechado é: **moeda virtual sem
compra, sem saque e sem conversão**. Qualquer mudança exige revisão
jurídica prévia no Brasil antes de qualquer linha de código de cobrança.

## 3. O que seria exigido se um dia houvesse pagamento real

Checklist mínimo (nada disto está implementado; é requisito para um projeto
futuro separado, com credenciais de teste primeiro):

**Antes de cobrar**
- [ ] Revisão jurídica/produto aprovada; termos de uso, política de
      reembolso, idade mínima e privacidade (LGPD) publicados.
- [ ] Catálogo de pacotes no servidor (preço em centavos inteiros);
      cliente escolhe o pacote, nunca digita o preço.
- [ ] Banco de dados transacional (não JSON solto) com tabelas de pedidos,
      pagamentos e ledger de moedas; backups e migrações.

**Criação da cobrança**
- [ ] Gravar o pedido **antes** de chamar o provedor: `order_id`,
      `user_id`, pacote, valor em centavos, moeda, status `pending`,
      `external_reference` único (= `order_id`) e chave de idempotência
      UUID v4 persistida.
- [ ] Enviar `X-Idempotency-Key` estável por tentativa lógica: retry com a
      mesma chave e mesmo payload; chave nova só para pedido novo.
- [ ] Access token só no backend, via variável de ambiente/cofre de
      segredos, sem fallback no código; ambientes teste/produção separados;
      rotação periódica e revogação imediata em vazamento.
- [ ] Cobrança/QR apenas em conversa privada com o comprador, com expiração
      curta e valor/pacote conferíveis na tela.

**Confirmação (webhook)**
- [ ] Endpoint HTTPS público só para notificações; validar `x-signature`
      (HMAC com o segredo de assinatura, que é **diferente** do access
      token), com tolerância de timestamp, comparação em tempo constante
      (`hmac.compare_digest`) e rejeição (401) sem processar nada se falhar.
- [ ] Responder 2xx rápido e processar em fila; deduplicar por ID do
      evento/pagamento (entrega repetida é esperada e deve ser inofensiva).
- [ ] Após notificação válida, consultar o pagamento na API
      (servidor→servidor) e conferir: `status == approved`, valor,
      `currency_id`, `external_reference`, método e recebedor batem com o
      pedido gravado. Notificação é aviso, não é prova de valor/status.
- [ ] Nunca creditar por comando do usuário nem por `payment_id` solto.

**Crédito exatamente uma vez**
- [ ] Transação única: travar o pedido, verificar transição
      `pending → approved → credited`, inserir no ledger com constraint
      `UNIQUE(payment_id)` / `UNIQUE(order_id, tipo='credito')` e só então
      somar o saldo. Segunda entrega do webhook encontra o crédito feito e
      não faz nada.
- [ ] Histórico do usuário (`/historico`) lendo do ledger, não de um saldo
      editável sem rastro.

**Pós-pagamento**
- [ ] Reembolso/chargeback/expiração revertem ou congelam o crédito
      correspondente, com registro no ledger e aviso ao usuário.
- [ ] Conciliação periódica pedidos × provedor × ledger, com alerta para
      divergência (aprovado sem crédito, crédito sem aprovação, valor ≠).
- [ ] Logs sem segredos nem dados pessoais desnecessários; rate limit e
      antifraude (limites por usuário/valor, revisão manual de atípicos).
- [ ] Testes com credenciais de teste/sandbox cobrindo: assinatura
      inválida, replay de webhook, duplo clique, timeout no retry,
      pagamento de outro usuário, valor divergente, reembolso.

## 4. Regras permanentes enquanto o escopo for virtual

1. Nenhum comando gera cobrança real, QR de pagamento ou pede
   `payment_id`; `/comprar` é compra **dentro do jogo, com moedas do jogo**.
2. `/sacar` é movimentação interna de moedas virtuais (ex.: cofre/prêmios
   para o saldo jogável) — nunca PIX, banco ou conversão em reais.
3. Sorteio/roleta usam só moedas virtuais sem valor monetário; prêmios não
   são resgatáveis fora do jogo.
4. Tokens só por variável de ambiente, sem fallback no código; `.env`,
   `usuarios.json` e backups fora do versionamento (ver `.gitignore`).
5. Se um token já apareceu em código/repositório, rotacionar — não basta
   apagar a linha.

## 5. Fontes consultadas (documentação pública, 2026-12-13)

- Mercado Pago Developers — Pix (Checkout Transparente): envio obrigatório
  de `X-Idempotency-Key` para evitar pagamentos em duplicidade.
  https://www.mercadopago.com.br/developers/pt/docs/checkout-api-payments/integration-configuration/integrate-pix
- Mercado Pago Developers — Notificações/Webhooks: assinatura secreta
  `x-signature`, validação da origem e consulta posterior do recurso.
  https://www.mercadopago.com.br/developers/en/docs/checkout-api-orders/notifications.md
- Mercado Pago Developers — Credenciais: access token é chave privada de
  backend, nunca compartilhar/expor; credenciais de teste × produção.
  https://www.mercadopago.com.br/developers/pt/docs/your-integrations/credentials.md
- Mercado Pago Developers — Preferências: `external_reference` identifica
  o pedido; após notificação, consultar `/v1/payments/{id}` e comparar
  `external_reference`, `transaction_amount` e `currency_id`, marcando como
  pago só com `status` aprovado e dados correspondentes.
  https://www.mercadopago.com.br/developers/pt/docs/checkout-bricks/wallet-brick/advanced-features/preferences
- OWASP Cheat Sheet Series — Webhook Security: verificação HMAC em tempo
  constante, tolerância de timestamp, deduplicação de eventos e handlers
  idempotentes contra replay/duplo processamento.
  https://cheatsheetseries.owasp.org/cheatsheets/Webhook_Security_Cheat_Sheet.html

*Auditoria feita só com leitura do código desta cópia e da documentação
pública acima. Nenhuma API de pagamento foi chamada e nenhum segredo é
reproduzido neste documento.*
