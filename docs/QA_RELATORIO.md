# QA_RELATORIO — Frente 20 (QA ponta a ponta)

Battle Royale Bot (Telegram, Python, moeda virtual) — cópia isolada
`~/workspace/battle-royale-agents/front-20/`. Esta frente **não corrigiu lógica
de produção** (frentes 1–19): o produto é a prova executável — harness de
partida simulada + suíte de regressão + esta lista explícita de bugs
reproduzidos. Sem push, sem chamadas externas, sem dinheiro real, nada
instalado (`telebot` ausente → stub local), token hardcoded nunca lido nem
revelado (env falsa forçada antes de qualquer import de produção).

## Arquivos entregues (só estes 3; produção intacta)

| Arquivo | O que é |
|---|---|
| `qa_harness.py` (941 linhas, executável) | Harness ponta a ponta: stub de `telebot` (`FakeBot` captura handlers/respostas), 6 jogadores falsos em 2 grupos, seed 42 e relógio fixo (2026-12-13 12:00 UTC, avançável), storage em diretório temporário, `FakePaymentService` sem rede. 15 cenários / 64 checks. CLI com `--json` e `--strict`. Ponto de ligação `register_extension()` + `FEATURE_PROBES` para os módulos novos. |
| `test_front20.py` (231 linhas) | Suíte `unittest` (stdlib): 7 testes de partida/invariantes, 12 testes de comportamento desejado marcados `@unittest.expectedFailure` (B01–B12), 5 testes-meta do harness. |
| `QA_RELATORIO.md` | Este relatório. |

Jogadores falsos: grupo A (-1001) = ana(1), bruno(2), carla(3);
grupo B (-1002) = diego(4), elisa(5), fabio_qa(6). Todos começam
saldo=100, escudo=1, roubos=5 (total do sistema = 600).

## Como rodar (comando + resultado exato, 2026-12-13)

```bash
cd ~/workspace/battle-royale-agents/front-20
PYTHONDONTWRITEBYTECODE=1 python3 qa_harness.py
# ... 64 linhas PASS/BUG/OBS/N/A ...
# Resumo: BUG=25 NOT_IMPLEMENTED=6 OBS=9 PASS=24 total=64
# Bugs reproduzidos: B01, B02, B03, B04, B05, B06, B07, B08, B09, B10, B11, B12
# exit 0  (todos os cenários executaram; bugs conhecidos reproduziram como documentado)

PYTHONDONTWRITEBYTECODE=1 python3 qa_harness.py --strict   # exit 1 (gate: há bug conhecido)
PYTHONDONTWRITEBYTECODE=1 python3 qa_harness.py --json     # {"counts": {"PASS": 24, "BUG": 25, "OBS": 9, "NOT_IMPLEMENTED": 6}, ...}

PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_front20 -v
# Ran 24 tests in 0.328s
# OK (expected failures=12)
# exit 0
```

Semântica de saída do harness: `0` = nada inesperado; `1` sem `--strict` =
regressão nova **ou** bug corrigido sem atualizar harness/testes;
`--strict` = `1` enquanto existir qualquer bug B01–B12 (usar como gate final
da integração).

## Cenários cobertos (S01–S15)

| Cenário | Cobertura | Resultado |
|---|---|---|
| S01 Partida completa | cadastro 6/2 grupos, /regras, /loja, /status, roubo **com** escudo (ana 100→59, bruno 100→141, escudo 1→0, total 600), roubo **sem** escudo (carla +4), doação ×2 + 3ª bloqueada, compra de escudo (diego 120→70, escudo 2), /top10 no grupo B, entradas inválidas sem mover moedas | 7 PASS, 1 BUG (B01) |
| S02 Cadastro/status | reentrada não reseta saldo (777 mantido), membro antigo, sem @username removido, não-cadastrado recusado | 3 PASS, 1 BUG (B08) |
| S03 Roubo | sucesso **e** falha sem escudo (varredura determinística de seeds: falha seed 0 −49, sucesso seed 1 +37, total sempre 600), auto-roubo, sem chances, atacante sem saldo, alvo sem saldo, @maiúsculo, reset no auto-roubo | 4 PASS, 2 BUG (B09, B10), 1 OBS |
| S04 Doação | 8 inválidas recusadas sem mover moedas, doar saldo inteiro, cross-group | 1 PASS, 1 BUG (B02), 1 OBS |
| S05 Ranking | ordena desc, limita 10, ranking do grupo B | 1 PASS, 1 BUG (B01) |
| S06 Loja/escudo | sem quantidade, pedir além dos slots, máximo, tudo-ou-nada, quantidades inválidas, MAX_SHIELDS=5 | 2 PASS, 1 BUG (B12), 3 OBS |
| S07 Entradas inválidas | matriz de 16 entradas (comando desconhecido, args extras, números gigantes, `/comprar_saldo` inválido…) sem crash | 1 PASS, 1 OBS |
| S08 Saldo negativo/tipos | saldo=−500/roubos=−3 no JSON, clamp ao salvar, `saldo="abc"/None`, `user_id=None`, float/bool nos serviços | 5 BUG (B07×2, B06×3), 1 OBS |
| S09 JSON corrompido | arquivo quebrado → próximo cadastro apaga todos; JSON lista/string/número; 1 registro quebrado no /top10 | 5 BUG (B05, B06×4) |
| S10 Pagamento | fluxo feliz fake, **replay ×3 (100→400)**, resgate por outro jogador, teto/quote | 1 PASS, 2 BUG (B03, B04), 1 OBS |
| S11 Identidade/grupos | mesmo jogador no 2º grupo, roubo cross-group, username duplicado | 3 BUG (B02×2, B09) |
| S12 Storage | lost update (1000→90), save sem atomicidade | 2 BUG (B10) |
| S13 Recarga | `recharge_balance` cunha +10000, sem handler hoje | 1 BUG (B11 latente) |
| S14 Resets | 119 min não reseta / 121 min reseta p/ 5, corte acima da base, data inválida/futura, limite de doação vira no dia seguinte (UTC) | 3 PASS, 1 OBS |
| S15 Features futuras | probes loja/inventário, admin/tesouro, sorteio, roleta, taxa 10% + evidência taxa=0 hoje (doar 10 entrega 10) | 6 NOT_IMPLEMENTED |

Extra na suíte: partida longa semeada de 200 comandos aleatórios
(seed 20261213) assertando invariantes a cada passo (saldo ≥ 0,
0 ≤ escudo ≤ 3, roubos ≥ 0, total ≤ 600 — moedas só saem via compra de
escudo) e determinismo do harness (duas execuções idênticas).

## Bugs reproduzidos (lista explícita — nada escondido)

| ID | Sev. | Bug | Evidência no harness |
|---|---|---|---|
| B01 | alta | `/top10` é global: ranking de um grupo expõe saldos do outro | S01: top do grupo B = bruno/carla/…; S05: top do B sem nenhum jogador do B |
| B02 | alta | Identidade global por `user_id`/`username`, sem isolamento por grupo | ana entra no grupo B e continua só com registro do A; doação diego(B)→ana(A) e roubo cross-group aceitos (S04/S11) |
| B03 | **crítica** | Replay de pagamento: `/verificar_pagamento` credita o mesmo `payment_id` aprovado N vezes (sem ledger; o próprio comentário em `payments.py` admite) | S10: 3 verificações → saldo 100→400 |
| B04 | **crítica** | Pagamento sem vínculo com o dono | S10: bruno resgata o pagamento da ana (+100) |
| B05 | **crítica** | JSON corrompido: `load()` devolve `{}` e o próximo `upsert` apaga **todos** os jogadores silenciosamente | S09: 6 jogadores → resta só o recém-chegado |
| B06 | alta | JSON válido mas malformado derruba comandos com exceção não tratada | S08/S09: `saldo="abc"` ValueError, `None` TypeError, JSON lista/string/número AttributeError no /status, 1 registro quebrado derruba o /top10 de todos |
| B07 | média | `saldo`/`roubos` negativos no JSON carregam sem clamp (só `escudo` é clampado); /status exibe −500 e `to_dict` mascara p/ 0 ao salvar | S08 |
| B08 | média | Cadastro só em `new_chat_members`: membro antigo nunca se registra; /status manda "enviar mensagem" mas nenhum handler registra | S02 |
| B09 | média | Username case-sensitive e sem atualização: `@BRUNO` não acha `bruno`; username duplicado/velho resolve p/ o 1º registro sem detectar conflito | S03, S11 |
| B10 | alta | Storage sem lock/atomicidade: `upsert` de objeto velho reverte saldo novo (lost update); `save()` sobrescreve o arquivo direto; upsert duplo atacante/alvo do /roubar apaga o reset no auto-roubo | S12: 1000→90; S03: reset p/ 5 sobrescrito, `last_roubo_reset` volta a `None` |
| B11 | alta (latente) | `ShopService.recharge_balance` cunha moeda grátis sem pagamento; hoje sem handler, mas o README promete `/recarregar` — se ligado como está, é exploit de cunhagem | S13: +10000 direto |
| B12 | média | `MAX_SHIELDS` configurável vs clamp hardcoded 3 em `models.py`: com `MAX_SHIELDS=5` o jogador paga escudos que somem ao persistir | S06: memória escudo=5, após salvar/ler =3, saldo debitado |

### Observações (comportamento atual questionável, não classificado como bug)

- O01 Roubo contra alvo com saldo 0 consome 1 chance do atacante.
- O02 Compra de escudo tudo-ou-nada (saldo p/ 2, pede 3 → compra 0); pedir
  além dos slots concede parcial sem avisar o corte.
- O03 `/comprar_escudo` sem quantidade compra 1 (default silencioso).
- O04 Limite de doação conta transações (2/dia), não valor: doar o saldo
  inteiro numa vez passa.
- O05 `last_roubo_reset` inválido força refill de chances; data futura trava o reset.
- O06 Serviços aceitam float/bool direto (doação 10.5 → saldo float;
  quantidade `True`=1); handler bloqueia float via `int()`, que por outro
  lado aceita `/doar +10`.
- O07 Compra de saldo sem teto (`MAX_RECHARGE_AMOUNT` só vale p/
  `recharge_balance`) e `payment_id` interpolado na URL sem `quote`
  (inspeção de código, nenhuma chamada de rede feita).
- O08 Validações do roubo acontecem depois do reset (ver B10/S03).

## Como o coordenador roda/adapta na integração

1. **Antes de integrar:** rode os dois comandos acima; devem dar exatamente
   os resultados citados. Qualquer `UNEXPECTED`/falha nova = a cópia mudou.
2. **Ao corrigir um bug Bxx:** o teste `expectedFailure` correspondente vira
   *unexpected success* e a suíte falha de propósito → remova o marcador
   daquele teste, remova/ajuste o cenário `BUG` no harness e o item de
   `BUGS`. Repita até `qa_harness.py --strict` sair 0.
3. **Ao ligar módulo novo** (loja/inventário, admin/tesouro, sorteio, roleta,
   taxa 10%): os probes de S15 detectam módulo/atributo presente, mas
   comportamento se valida registrando um checker — sem editar os cenários:

   ```python
   from qa_harness import register_extension, run_all
   def check_taxa(w):  # w = QAWorld com os 6 jogadores já cadastrados
       w.dispatch(1, "/doar 100 @bruno")
       return w.user(2).saldo == 190, f"bruno={w.user(2).saldo} (esperado +90, tesouro +10)"
   register_extension("taxa_10", check_taxa)
   ```
   Expectativas mínimas de cada feature estão em `FEATURE_PROBES[...]["esperado"]`
   (conservação de moedas, anti-replay, seed reproduzível, arredondamento da
   taxa p/ valores não múltiplos de 10 a definir). Atenção: com a taxa ligada,
   S01/S04 (doação entrega 100%) e o invariante `total ≤ 600` precisam ser
   atualizados p/ incluir o tesouro na conservação.
4. **Novos comandos** entram sozinhos se registrados via
   `bot.message_handler(commands=[...])`: basta `w.dispatch(uid, "/comando ...")`.
   Para pagamento real continua valendo o fake — nunca apontar o harness
   p/ a API de verdade.

## O que não foi mexido

- Nenhum arquivo de produção editado (`bot_handlers.py`, `config.py`,
  `game.py`, `models.py`, `payments.py`, `shop.py`, `storage.py`, `updat.py`,
  `README.md` — timestamps originais), nenhum repo/ledger tocado, sem push.
- Nada instalado; `telebot` continua ausente (stub em memória). Sem rede,
  sem dinheiro real, token hardcoded não lido/revelado (env falsa forçada).
- Sem `__pycache__` nem `usuarios.json` criados na cópia
  (`PYTHONDONTWRITEBYTECODE=1`, storage só em diretório temporário).
