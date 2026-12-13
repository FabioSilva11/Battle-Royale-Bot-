# Battle Royale Bot (Telegram)

Bot de Telegram em Python (`pyTelegramBotAPI`) de moedas virtuais:
batalha nos grupos (roubar, doar, ranking), compras e financeiro no
privado do bot, sorteio diário, roleta, cofre e empréstimo entre
jogadores com juros e débito automático. Regras completas:
[`docs/REGRAS.md`](docs/REGRAS.md).

> **Moeda 100% virtual, sem dinheiro real.** Não se compra moeda com
> PIX/cartão, não se saca para banco/PIX e moeda não vale reais.
> `/comprar` gasta moedas do jogo; `/sacar` guarda no cofre interno com
> taxa de 10% em moedas virtuais para o tesouro do admin.
> Ver `docs/PAGAMENTOS_SEGURANCA.md`.

## Regras

- Começo: **100 moedas, 1 escudo (máx. 3), 5 ataques/dia** para todo mundo,
  resetando à **meia-noite 00:00 America/Boa_Vista** (configurável por
  `DAILY_RESET_TIME`/`DAILY_RESET_TIMEZONE` e pelo admin), sem acumular.
  Reset diário também repõe o escudo gratuito (0→1), libera sorteio,
  roleta (3 giros/dia) e recebimentos de doação. Saldo, cofre, inventário,
  histórico e itens comprados **não** somem no reset.
- **Roubo nunca é garantido.** Sem escudo: 50% rouba / 50% falha e perde
  moedas para o alvo (de 15% a 100% do saldo de quem perde — dá para zerar, nunca negativar).
  Com escudo: **20% quebra o escudo e rouba na mesma ação**; 80% bloqueado
  (consome 1 escudo e o atacante perde moedas para o alvo). Probabilidades
  configuráveis pelo admin com limites (roubo 10–90%, quebra 5–80%).
- **Anti-repetição e vingança:** a mesma pessoa não rouba a mesma pessoa
  2x no mesmo dia. Quem foi atacado (deu certo ou não) ganha 1
  contra-ataque — `/vinganca @usuario` (ou `/contra_ataque`) — contra o
  atacante, válido até a meia-noite, sem gastar os 5 ataques diários e
  podendo ser tentado mesmo com saldo zerado. Vingança não gera vingança.
- Doação: alvo recebe no máximo **2 doações e 100 moedas/dia**.
- Loja (moeda virtual, confirmação em 2 etapas, preço vai ao tesouro):
  `escudo` 50 (máx. 3), `reset_ataques` 100 (repõe os 5 ataques, teto
  2 resets/dia), `participacao_extra` 30 (teto 2 extras/dia no sorteio),
  `amuleto` 80 (máx. 3), cosméticos únicos. Preços/tetos: admin.
- Sorteio diário **gratuito** (1 participação + extras compráveis),
  prêmio de 50 moedas financiado pelo tesouro quando há saldo nele.
- Roleta: 20 moedas/giro, **máx. 3 giros/dia**, tabela em `/roleta tabela`
  (retorno esperado 90% do custo; prêmio financiado pelo tesouro).
- Cofre: `/sacar <valor>` cobra taxa de 10% (mín. 10) p/ o tesouro e guarda
  o líquido protegido de roubo; `/retirar_cofre` volta sem taxa.
- Saldo zero: resgate de +10 moedas 1x/dia.
- Um grupo-casa por jogador: ranking/roubo/doação isolados por grupo.
- **Identidade imutável:** a chave é o `user_id` do Telegram; trocar
  nome/@ não perde saldo nem foge de dívida/vingança. Alvo por menção
  tocável (`text_mention`), @ atual (case-insensitive) ou reply.
- **Matriz de comandos:** batalha/ranking/doação só no grupo;
  loja/roleta/cofre/inventário/histórico/admin e aceitar/recusar/pagar
  empréstimo só no privado; regras/status/sorteio/emprestar/
  emprestimos nos dois. Lugar errado = recusa sem mutação.
- **Empréstimo com juros + débito automático:** `/emprestar <valor>
  @usuario [juros%]` (padrão 10%, teto do admin até 30%, juros
  simples), principal 10–300, oferta expira em 24h, devedor aceita no
  privado, vencimento em 7 dias, um ativo por devedor e teto de 3 por
  credor. Assim que o saldo do devedor alcança o restante, debita
  automaticamente para o credor; vencido não compra nem retira do
  cofre e o débito alcança o cofre. Ranking pelo saldo líquido.

Balanceamento medido (EV e simulação de 30 dias): `docs/BALANCEAMENTO.md`,
reproduzível com `python3 -m tools.balance_simulation`.

## Comandos

Grupo: `/roubar @usuario` `/vinganca @usuario` `/doar <valor> @usuario` `/top10`
Privado: `/loja` `/comprar <item> [qtd]` `/confirmar <codigo>`
`/cancelar_compra` `/comprar_escudo` `/inventario` `/historico`
`/roleta [tabela]` `/sacar <valor>` `/confirmar_saque` `/retirar_cofre`
`/aceitar_emprestimo` `/recusar_emprestimo` `/pagar_emprestimo [valor]`
Ambos: `/regras` `/status` `/sorteio` `/sorteio_status`
`/emprestar <valor> @usuario [juros%]` `/emprestimos`
`/comprar_saldo` e `/verificar_pagamento` (desativados: sem dinheiro real)

Admin (`ADMIN_IDS`): `/admin relatorio|preco <item> <valor>|roubo <10-90>|
escudo <5-80>|ataques <1-20>|teto_reset <0-3>|teto_sorteio <0-5>|juros <0-30>|
reset [HH:MM] [fuso]|banir <id>|desbanir <id>|auditoria` e `/sortear`.

## Estrutura (blocos estilo Android)

```
battle-royale-bot/
  main.py                  # entrada simples (updat.py = compatibilidade)
  run_tests.py             # suíte completa isolada por arquivo
  battle_royale/
    core/config.py         # env, limites, sem segredo hardcoded
    domain/                # user.py, ranking.py, loan.py
    data/                  # user_repository.py, loan_repository.py, state_store.py
    services/              # game, shop, admin, raffle, roulette, loan,
                           # identity, treasury, payment, registration, daily_reset
    presentation/          # bot_handlers + handlers por área + common (matriz)
    utils/parsing.py
  tests/                   # test_front01..20, test_daily_reset, harness
  tools/                   # qa_harness, balance_simulation, simulation
  docs/                    # balanceamento, economia, segurança, Telegram
```

## Rodar e testar

```bash
cp .env.example .env   # defina TELEGRAM_BOT_TOKEN e ADMIN_IDS (nunca no código)
pip install -r requirements.txt
python3 main.py
PYTHONDONTWRITEBYTECODE=1 python3 run_tests.py        # suíte completa, sem rede
PYTHONDONTWRITEBYTECODE=1 python3 -m tools.qa_harness # QA ponta a ponta
```

Fontes de moedas: boas-vindas (100, 1x), sorteio (50/grupo/dia),
prêmios de roleta (EV < custo) e resgate (+10 se saldo zero).
Sumidouros: loja, custo líquido da roleta e taxa de saque — tudo
reciclado pelo tesouro do admin, que financia sorteio e roleta.
