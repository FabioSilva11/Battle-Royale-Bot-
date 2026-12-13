# Battle Royale Bot — todas as regras

Moeda **100% virtual**: não se compra moeda com dinheiro real, não se
saca para banco/PIX, moeda não vale reais. `/comprar_saldo` e
`/verificar_pagamento` estão desativados. A batalha acontece **nos
grupos**; compras e financeiro são no **privado do bot**.

## Identidade (não dá para fugir trocando de nome)

- Sua identidade é o seu **`user_id` do Telegram**, que nunca muda.
  Nome, sobrenome e @username são só atributos, atualizados a cada
  interação, sem tocar saldo, escudos, contadores nem dívidas.
- Alvo de `/roubar`, `/vinganca`, `/doar` e `/emprestar` pode ser:
  **menção tocável** (`text_mention`, carrega o `user_id` — funciona
  sem @ e após troca de nome), **@username atual** (case-insensitive)
  ou **reply** à mensagem da pessoa.
- @ antigo não acha mais ninguém (e pode passar a ser de outra
  pessoa); menção tocável e reply acham a pessoa certa.
- Cada jogador tem **um grupo-casa** (o do primeiro registro).
  Ranking, roubo, doação e empréstimo só valem dentro dele; homônimo
  em outro grupo nunca é atingido. Saldo é único/global.
- Sem @username você joga normalmente; só não é achado pelo @ (reply
  e menção tocável funcionam). Bots não são registrados.

## Onde cada comando funciona

| Lugar | Comandos |
|---|---|
| Só no **grupo** | `/roubar`, `/vinganca`, `/contra_ataque`, `/top10` (ranking no chat), `/doar` |
| Só no **privado** | `/loja`, `/comprar`, `/comprar_escudo`, `/confirmar`, `/cancelar_compra`, `/roleta`, `/sacar`, `/confirmar_saque`, `/retirar_cofre`, `/inventario`, `/historico`, `/aceitar_emprestimo`, `/recusar_emprestimo`, `/pagar_emprestimo`, `/admin` |
| **Grupo e privado** | `/regras`, `/status`, `/sorteio`, `/sorteio_status`, `/sortear` (admin), `/emprestar`, `/emprestimos` |

Comando no lugar errado é recusado com orientação e **sem nenhuma
mutação** (nem cadastro, nem reset, nem débito).

## Começo e reset diário

- Novo jogador: **100 moedas, 1 escudo (máx. 3), 5 ataques/dia**,
  uma única vez. Reentrar/mandar mensagem nunca reseta nada.
- **Reset diário à meia-noite 00:00 America/Boa_Vista** (configurável
  por env e pelo admin), idempotente: reiniciar o bot não reseta 2x;
  se estava desligado, aplica uma vez ao voltar, sem acumular dias.
- O reset repõe: ataques (5, sem acumular), escudo gratuito (0→1,
  sem passar do máximo), sorteio, giros de roleta (3/dia),
  recebimentos de doação, alvos já atacados e vinganças expiram.
- **Não** somem no reset: saldo, cofre, inventário, histórico, itens
  e escudos comprados, empréstimos ativos.
- Saldo zerado: resgate de **+10 moedas 1x/dia** ao ver o `/status`.

## Roubo, escudo e vingança

- **5 ataques por dia** para todo mundo. Reset de ataques comprável
  na loja (100 moedas, teto **2 resets/dia**).
- **Roubo nunca é garantido.** Sem escudo: **50%** rouba, **50%**
  falha e perde moedas para o alvo (admin configura 10–90%).
- Valor transferido: **15% a 100% do saldo de quem perde** (alvo no
  sucesso, atacante na falha), uniforme. Dá para **zerar**, nunca
  ficar negativo. Chance de zerar simulada: 6% com 1 atacante, 41%
  com 5 atacantes na mesma pessoa, 62% gangue de 10 contra rico.
- Com escudo: **20% quebra o escudo e rouba na mesma ação**; **80%**
  bloqueado — consome 1 escudo e o atacante perde moedas para o alvo
  (admin configura 5–80%). Escudo é consumido nos dois desfechos.
- Amuleto (loja): bloqueia 1 roubo quando você está sem escudo,
  consumido, sem perda de moedas de ninguém.
- **Anti-repetição:** a mesma pessoa não rouba a mesma pessoa 2x no
  mesmo dia (tentativa barrada não gasta chance).
- **Vingança/contra-ataque:** quem foi atacado — deu certo, falhou ou
  foi bloqueado — ganha **1** `/vinganca @usuario` contra o atacante,
  válido até a meia-noite, **sem gastar** os 5 ataques, podendo ser
  tentado **mesmo com saldo zerado** (se falhar zerado, perde 0).
  Mesmas chances do roubo normal. Vingança não gera nova vingança.
- Não pode roubar a si mesmo, sem saldo (exceto vingança) ou alvo
  sem saldo; tentativa inválida não consome chance nem escudo.

## Doação

- `/doar <valor> @usuario` no grupo. Destinatário recebe no máximo
  **2 doações e 100 moedas por dia** (anti-funil de conta secundária).
- Quem tem empréstimo ativo não doa (não esconde moeda da dívida).

## Loja, roleta, sorteio e cofre (privado, moeda virtual)

- Loja em 2 etapas (`/comprar` → `/confirmar <codigo>`, expira em
  2 min), preço sempre do servidor, vai para o **tesouro do admin**:
  escudo 50 (máx. 3), reset de ataques 100 (teto 2/dia),
  participação extra no sorteio 30 (teto 2/dia), amuleto 80
  (máx. 3), cosméticos únicos. Preços/tetos: admin.
- **Roleta:** 20 moedas/giro, **máx. 3 giros/dia**, tabela pública em
  `/roleta tabela`, retorno esperado **90%** do custo; custo alimenta
  o tesouro e prêmio é financiado por ele.
- **Sorteio diário gratuito:** 1 participação grátis/dia por grupo
  (`/sorteio`), extras compráveis; prêmio de 50 moedas financiado
  pelo tesouro, resultado à meia-noite ou com `/sortear` do admin
  (seed verificável).
- **Cofre:** `/sacar <valor>` (mín. 10) guarda no cofre protegido de
  roubo, com **taxa de 10% em moedas virtuais** para o tesouro;
  `/retirar_cofre` volta sem taxa. Cofre não entra no ranking.

## Empréstimo entre jogadores (juros + débito automático)

- `/emprestar <valor> @usuario [juros%]` no grupo ou privado: juros
  **padrão 10%**, teto configurável pelo admin até **30%**
  (`/admin juros <0-30>`), **juros simples, sem compor**, arredondado
  para cima (ex.: 55 a 10% → juros 6, devido 61).
- Principal entre **10 e 300** moedas; mesmo grupo-casa; sem
  auto-empréstimo; credor precisa ter o saldo; **um empréstimo ativo
  por devedor**; teto de **3 ativos por credor** (e 5 ofertas
  pendentes); quem deve não empresta.
- Oferta **expira em 24h**. Devedor **aceita/recusa no privado**
  (`/aceitar_emprestimo`, `/recusar_emprestimo`; `/emprestimos` lista
  os seus como credor e devedor). Ao aceitar, o principal sai do
  credor e entra no devedor; **vencimento em 7 dias**, sem multa que
  compõe.
- **Débito automático:** assim que o saldo do devedor alcança o
  restante devido, o valor é debitado na hora e creditado ao credor
  — verificado após cada comando (roubo, doação, sorteio, roleta,
  status…) e no reset diário, de forma idempotente e transacional,
  com registro no histórico dos dois e aviso. Se ao aceitar o saldo
  já alcança o total, quita no ato.
- Pagamento manual quando quiser: `/pagar_emprestimo [valor]` no
  privado (parcial permitido; usa saldo e depois cofre).
- **Anti-calote:** devedor vencido **não compra, não retira do
  cofre** até quitar, e o débito automático vencido **alcança o
  cofre** (esconder moeda lá não evita a dívida). Com dívida ativa,
  mesmo em dia: não doa, não gira roleta e não saca para o cofre.
  Comprar item em dia é permitido (uso legítimo do principal).
- Ranking (`/top10`) é pelo **saldo líquido**: saldo menos dívida
  ativa — moeda emprestada não compra o topo.

## Admin

- Só `ADMIN_IDS` do ambiente, no **privado**: relatório, preços,
  probabilidades (roubo 10–90%, quebra de escudo 5–80%), ataques/dia,
  tetos diários, teto de juros, horário/fuso do reset, banir/desbanir
  e auditoria de toda ação. Tesouro recebe taxas/preços e financia
  sorteio e roleta. Banido não joga.

## Economia (fontes × sumidouros)

Fontes: boas-vindas (100, 1x), sorteio (50/grupo/dia), prêmios de
roleta (EV < custo) e resgate (+10 se saldo zero). Sumidouros: loja,
custo líquido da roleta e taxa de saque — reciclados pelo tesouro.
Roubo, doação e empréstimo são soma zero entre jogadores (juros é
transferência devedor→credor, não cunhagem). Balanceamento medido em
`docs/BALANCEAMENTO.md`.
