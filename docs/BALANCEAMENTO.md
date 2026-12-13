# Balanceamento e justiça (medido, reproduzível)

`PYTHONDONTWRITEBYTECODE=1 python3 -m tools.balance_simulation`
(seed fixa; 100 mil ataques/cenário; simulação de 30 dias, 100 jogadores
com estratégias mistas: atacantes, poupadores de cofre, roleta/loja e
10 ricos comprando reset de ataques todo dia vs 10 ricos que não compram).

## Valor esperado por ataque

| Cenário | EV do atacante |
|---|---|
| Sem escudo, saldos 100×100 | +0,15 moeda (≈0, soma zero, justo) |
| Pobre (20) atacando rico (200) | +22,76 (sistema se autoequilibra) |
| Rico (200) atacando pobre/novato (20) | −22,33 (farmar novato dá prejuízo) |
| Contra escudo (20% quebra+rouba / 80% bloqueado), 100×100 | −15,24 (escudo protege de verdade) |

Transferência: uniforme entre 15% e 100% do saldo de quem perde (regra do Fabio, 2026-12-13; chance de zerar simulada: 6% com 1 atacante, 41% com 5 atacantes contra a mesma vítima, 62% gangue de 10 contra rico com 500). Números de EV abaixo são da faixa antiga e devem ser remedidos;
saldo nunca fica negativo; roubo/doação conservam moedas.

## Roleta, sorteio, doação

- Roleta: custo 20, prêmio esperado 18, **RTP 90%**, EV −2/giro, máx.
  3 giros/dia. Prêmios pagos do tesouro (custo alimenta o tesouro).
- Sorteio: grátis, prêmio 50/grupo/dia financiado pelo tesouro; extras
  compráveis 30 moedas, teto 2/dia.
- Doação: máx. 2 recebimentos **e 100 moedas/dia** por destinatário
  (conta secundária não funila tudo para a principal).

## Resets compráveis (moeda virtual, com teto)

- Ataques: 5/dia p/ todos, reset à meia-noite; `reset_ataques` custa
  100 (p/ o tesouro), teto 2/dia. EV de 5 ataques extras entre iguais
  ≈ 0, então o preço é sumidouro: na simulação de 30 dias, rico que
  compra reset todo dia terminou com média **40,3** contra **290,9** do
  rico que não compra — rico não compra vitória infinita.
- Escudo comprável até 3; roleta máx. 3 giros/dia no total.

## Simulação de 30 dias (100 jogadores)

Saldo médio final 113,2 (mediana 16, ninguém zerado — resgate +10/dia
destrava saldo zero), tesouro 6.595, cunhagem líquida 570 em 30 dias
(sorteio/resgate não financiados pelo tesouro), sumidouro de loja
10.650. Economia deflacionária controlada, sem inflação: fontes
(boas-vindas 1x, sorteio 50/dia/grupo, roleta EV<custo, resgate) são
menores que os sumidouros (loja, roleta líquida, taxa de saque 10%),
e o tesouro recicla taxas/preços para financiar prêmios.
