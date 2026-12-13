# Frente 17 — Anti-abuso e balanceamento da economia

Simulação reproduzível: `simulation.py` (stdlib, seeds fixas, sem importar o
bot). Testes: `test_front17.py`.
Comandos: `PYTHONDONTWRITEBYTECODE=1 python3 simulation.py` (~4s) e
`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_front17 -v` (10 testes OK).

## 1. Mapa fontes × sumidouros (código atual desta cópia)

| Tipo | Item | Valor | Onde |
|---|---|---|---|
| Fonte | Boas-vindas (só usuário novo) | **+100**, 1 escudo, 5 roubos | `bot_handlers.py:44-53`, `models.py:12-14` |
| Fonte | Compra de saldo via PIX (dinheiro real, fora do escopo virtual) | até 10.000/recarga, sem teto diário visível | `shop.py:33-39`, `config.py:16` |
| Sumidouro | Escudo (máx. 3) | **−50**/unidade — **único sumidouro** | `shop.py:12-31`, `config.py:12,15` |
| Transferência | Roubo 50/50, ganho/perda `randint(1, saldo//2)`; escudo força perda do atacante p/ o alvo | zero-sum | `game.py:100-153` |
| Transferência | Doação: alvo ≤2 recebimentos/dia, **sem teto de valor, sem taxa, sem teto do doador** | zero-sum | `game.py:76-98` |
| Limite | Roubos 5 a cada 2h, não acumulam (máx. teórico 60/dia) | — | `config.py:10-11`, `game.py:48-64` |

**Não existe roleta, sorteio nem taxa nesta cópia** (grep vazio). Os cenários
I/N abaixo são hipotéticos, para as frentes 10/12/13 adotarem já balanceados.

Hipóteses da simulação populacional: 200 jogadores +5 novos/dia, 30 dias,
4 janelas de roubo/dia (≈8h ativo), 70% de atividade por janela, 60% alvo
aleatório / 25% rouba o mais rico / 15% passivo, compra escudo até 1 se
saldo ≥150, doação honesta rara (5%/dia, 20 moedas, rico→pobre). Sensibilidade
com 2 janelas/dia no cenário J — conclusões não mudam.

## 2. Números (30 dias, seed fixa)

| Cenário | Supply final | Mediana | Gini | % saldo 0 | Player-days em 0 |
|---|---|---|---|---|---|
| A atual, fechada (200, sem inflow) | 10.900 / 20.000 emitidos | 50 | 0,397 | 9,0% | 354 |
| B atual, +5 novos/dia (350) | 19.550 / 35.000 | 53,5 | 0,421 | **12,9%** | **706** |
| J atual, baixa atividade (2 janelas) | 19.300 / 35.000 | 46 | 0,423 | 11,1% | 480 |
| K atual, ninguém compra escudo | 35.000 / 35.000 | 88 | 0,398 | 4,9% | 272 |
| **C proposta** (ver §4) | 20.528 / 35.960 | 49,5 | **0,374** | **2,0%** | **96** |

Leitura: **não há inflação — há deflação + travamento.** O escudo queimou
15.450 em B (44% de tudo que entrou); a mediana cai de 100 para ~50 em um mês
mesmo com inflow. Sem compra de escudo (K) o supply se conserva (roubo/doação
são zero-sum), mas ainda assim 4,9% zeram. O problema central não é emissão,
é **distribuição e o penhasco do saldo zero**.

EV de um roubo (20.000 tentativas, cenário G): pobre(5)→rico(500) **+62,1**;
rico(500)→pobre(5) **−62,9**; iguais(100) −0,4. Ou seja, o roubo já é
redistributivo (quem rouba mais pobre paga caro) — **desde que o saldo seja
>0**. Com saldo exatamente 0, `game.py:110-111` bloqueia roubar, não há
faucet diário, e a única saída é doação alheia (≤2/dia, depende de boa
vontade) ou PIX. É um estado absorvente: 706 player-days presos em B.

## 3. Exploits encontrados

1. **Farm de boas-vindas com contas múltiplas (grave, confirmado).**
   Reentrar com a *mesma* conta não refarma (`bot_handlers.py:44-53` só cria
   se não existir; chave é `user_id`). Mas cada conta nova nasce com 100
   doáveis e o teto é só de *quantidade de recebimentos* (2/dia), sem teto de
   valor: **2 alts/dia doando 100 = +200/dia para a principal, 6.100 em
   30 dias** (cenário D), sem jogar. Com k contas principais em rodízio,
   extrai-se 200k/dia. Taxa de 10% sozinha só reduz para 180/dia (L); teto
   de recebimento de 100/dia sozinho, para 100/dia (M). Lock temporário de
   7 dias só atrasa (pipeline de alts maduras rende o mesmo após 1 semana).
2. **Conluio via escudo (contorna o teto de doação, mas hoje não lucra).**
   Alt atacando principal com escudo transfere forçado `randint(1, 50)`,
   média **25,4** (cenário F), mas repor o escudo custa 50 → líquido
   **−24,6/escudo**. ⚠️ Se alguma frente baratear o escudo para <~26, isso
   vira farm ilimitado sem teto de doação. Com alt rico (saldo acumulado),
   a transferência média escala com `saldo_alt/4` — por isso o teto por
   roubo em §4.
3. **Lavagem do saldo bloqueado via roleta/sorteio (risco p/ 10/12/13).**
   Se boas-vindas forem bloqueadas para doação mas puderem comprar giro/
   bilhete, o prêmio (doável) lava o bloqueio com RTP de retorno. Prêmio
   oriundo de saldo bloqueado tem de nascer bloqueado, ou giro/bilhete só
   com saldo "ganho".
4. **Reset de dados = re-farm geral.** `storage.py:16-19`: JSON corrompido →
   `load()` retorna `{}` → todos os jogadores são recriados com +100.
   E `models.py:27`: registro sem `saldo` volta com 0 (travado, §2).
5. **Whale via PIX** (só registro, dinheiro real fora do escopo): recarga
   até 10.000 sem teto diário visível compra o topo do ranking; quem
   implementar deve decidir teto/cooldown e se saldo comprado é doável
   (se for, vira canal de transferência entre contas).

## 4. Ajustes recomendados (cenário C, já simulado)

| Ajuste | Valor | Efeito medido |
|---|---|---|
| Boas-vindas **não doáveis** (só doa saldo acima de 100 / campo de saldo bloqueado separado) | permanente | alt-farm 200/dia → **0/dia** (E) |
| Teto de recebimento por doação | **100 moedas/dia** (além dos 2 recebimentos) | sozinho: farm 200→100/dia (M) |
| Taxa de doação queimada | **10%** | sozinha: farm 200→180/dia (L); é sumidouro, não anti-alt |
| Resgate anti-travamento | **+10/dia só se saldo == 0**, 1×/dia, não doável | % zero 12,9→2,0; player-days 706→96 |
| Teto por roubo (ganho, perda e perda forçada por escudo) | **100** | EV pobre→rico 62→39 (ainda recupera), corta swing de whale/conluio (H) |
| Preço do escudo | **manter 50** | <26 ativa o exploit 2; >50 agrava deflação e pune pobre |
| Roleta (quem fizer) | custo **10**, RTP **85–90%**, máx. **1–2 giros pagos/dia**, prêmio máx. ≤150 | ver abaixo |
| Sorteio (quem fizer) | bilhete **10**, pool **90%** dos bilhetes (10% queima), máx. **5 bilhetes/jogador/dia** | sumidouro = 10% do volume |

Por que resgate só de 10 e só no zero: testei +25/dia para saldo<25 e as
fontes saltaram de 35.000 para 60.850 (inflação de verdade, mediana 62) —
resgate generoso vira a faucet principal. Com +10 só no zero: fontes 35.960,
supply final 20.528 ≈ atual 19.550, Gini 0,421→0,374.

Roleta: custo 20/RTP 72,5%/5 giros-dia drena 20.000→1.260 e zera 37% em
30 dias (I); custo 10/RTP 82,5%/3 giros-dia ainda zera 28,5% (N) — sem outra
renda, qualquer RTP<100% consome os 100 iniciais em ~1 mês de jogo diário
(perda esperada/dia = giros × (custo − EV do prêmio)). Orçamento de
sumidouro sustentável medido em B ≈ 1,5 moeda/jogador/dia (escudos) + inflow
de boas-vindas; roleta deve caber nisso: perda esperada ≤2/dia/jogador.
Giro grátis diário, se houver, com EV de prêmio ≤3 (EV 8+ = faucet maior
que todas as outras juntas).

Anti-alt complementar (barato, sem tentar detectar multi-conta no Telegram):
doação só após a conta ter ≥7 dias **e** alguma atividade (roubou/foi
roubada); alerta de velocidade (mesmo alvo recebendo o teto todo dia de
contas novas). A defesa real é econômica: conta nova valer ~0 transferível.

## 5. Invariantes verificadas (`test_front17.py`, 10 testes)

Conservação fora das fontes/sumidouro (`supply == faucets − sinks` todo dia,
cenários atual e proposto), nenhum saldo negativo (inclusive roubo 1×1000 e
1000×1, zero-sum exato), teto de 2 recebimentos, teto de 3 escudos, saldo 0
bloqueado, alt-farm atual = 200/dia e proposto = 0, conluio de escudo com
líquido negativo a 50, RTP da roleta <1, mesma seed → mesmo resultado.

## 6. O que não foi mexido

Nenhum arquivo existente foi editado (`game.py`, `shop.py`, `config.py`,
handlers, storage só lidos). Arquivos novos apenas: `simulation.py`,
`ECONOMIA.md`, `test_front17.py`. Sem push, sem chamadas reais, sem dinheiro
real. Limites: comportamento de jogador é hipótese (§1) — atividade e compra
de escudo reais podem deslocar os números, mas os exploits 1–2 e o
travamento no zero são estruturais (seguem das regras, não das hipóteses).
