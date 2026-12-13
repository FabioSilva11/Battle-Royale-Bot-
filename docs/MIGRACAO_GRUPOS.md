# Frente 6 — modelo de grupo e migração

## Decisão (menos destrutiva)
**Usuário global com ranking/alvo filtrados por grupo.** A chave de
`usuarios.json` continua `str(user_id)` e o formato do registro não muda
(`group_id`, `user_id`, `nome`, `sobrenome`, `user_name`, `saldo`,
`roubos`, `escudo`, `last_roubo_reset`, `recebimentos_data`,
`recebimentos_hoje`). Nenhum chamador de escrita (`get`/`upsert`/
`add_if_absent`) muda.

Alternativa rejeitada nesta frente: usuário por `(group_id, user_id)`
(saldo separado por grupo). Exigiria re-chavear o arquivo
(`"123"` → `"-1001:123"`), passar `group_id` em todas as leituras/escritas
(status, loja, pagamentos, jogo) e decidir o destino do saldo atual ao
entrar num segundo grupo. Se o produto quiser saldos independentes por
grupo, essa é a migração futura — as consultas desta frente já recebem
`group_id` explícito, então nada aqui bloqueia esse passo.

## Semântica resultante
- `group_id` gravado = grupo "casa" do usuário (o do primeiro registro).
- `/top10`: só usuários com `group_id == message.chat.id`; empate por
  saldo desc → `@username` normalizado (casefold) → `user_id` asc;
  grupo vazio responde "Nenhum usuário registrado neste grupo ainda."
- `/roubar` e `/doar`: alvo buscado só no mesmo grupo, case-insensitive
  (`@Ana` = `ana`); atacante/doador registrado em outro grupo é recusado
  antes de chamar o jogo — sem isso, saldo global vazaria entre grupos
  mesmo com alvo filtrado.
- Registro legado sem `group_id` (ausente/`None`): pertence a grupo
  nenhum (fail-closed) — fora de ranking e de alvo até migrar.
- Limitação assumida: quem já está registrado num grupo não joga em
  outro com o mesmo saldo; não há saldo por grupo neste modelo.

## Migração do `usuarios.json` atual
1. Nada a fazer para registros que já têm `group_id`: funcionam como estão.
2. Registros sem `group_id`: usar `ranking.migrate_legacy_records(data,
   default_group_id=...)` — função pura, não muta a entrada, não muda
   chave nem saldo. Só passe `default_group_id` se a instalação for de
   grupo único conhecido; caso contrário deixe sem preencher (continuam
   fora do jogo) e revise manualmente a que grupo cada um pertence.
3. Confira o relatório retornado (`sem_group_id_restantes`,
   `usernames_duplicados_no_grupo` — duplicata case-insensitive no mesmo
   grupo indica dado legado a corrigir) antes de salvar. Salvar é via
   storage (atomicidade/lock são da frente 7; esta frente não faz I/O
   de migração).
4. Não há re-chaveamento nem conversão de valores nesta migração.

## Notas de integração
- Novos chamadores: sempre `storage.get_by_username(mention,
  group_id=message.chat.id)`, `storage.top10(group_id)`,
  `storage.users_in_group(group_id)`, ou as funções puras de `ranking.py`
  (`rank_users`, `find_target_in_group`, `format_top10`,
  `belongs_to_group`, `normalize_username`).
- `storage.get_by_username(username)` sem `group_id` mantém o
  comportamento global antigo só por compatibilidade (agora
  case-insensitive e determinístico); **não usar em comandos de jogo**.
  `group_id=None` explícito é fail-closed (retorna `None`) — o sentinela
  `_GROUP_UNSET` em `storage.py` distingue os dois casos.
- `group_id` int vs str é tolerado na comparação (`-1001` == `"-1001"`);
  o formato gravado deve continuar int (id do chat do Telegram).
- Ponto de atenção fora desta frente: o handler de boas-vindas não
  atualiza `group_id` de quem já existe (ex.: migração de grupo para
  supergrupo muda o chat id) — quem cuidar do welcome deve decidir isso;
  com o modelo global, atualizar `group_id` move o usuário de grupo.
- Não tocado: atomicidade/lock/`load`/`save`/`upsert` do storage
  (frente 7), `models.py` (frente 8), regras de roubo/doação em
  `game.py` (frentes 3–5).
