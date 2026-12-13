# Conferência com a documentação oficial — Telegram Bot API / pyTelegramBotAPI

Frente 18. Consulta feita em 2026-12-13, só leitura de documentação pública
(nenhuma chamada real ao Telegram). Na data, a referência oficial estava na
**Bot API 10.5** e a documentação do pyTelegramBotAPI consultada foi a da
versão **4.26.0**. Regras do jogo não foram alteradas; os ajustes são só de
compatibilidade em `bot_handlers.py` e `updat.py`.

## Fontes

- Bot API (referência): https://core.telegram.org/bots/api
  - `banChatMember`: https://core.telegram.org/bots/api#banchatmember
  - `unbanChatMember`: https://core.telegram.org/bots/api#unbanchatmember
  - `sendMessage`: https://core.telegram.org/bots/api#sendmessage
- Changelog da Bot API: https://core.telegram.org/bots/api-changelog
- Bots FAQ (privacy mode, limites de envio, polling × webhook):
  https://core.telegram.org/bots/faq
- Bot Features (comandos): https://core.telegram.org/bots/features
- pyTelegramBotAPI (TeleBot): https://pytba.readthedocs.io/en/4.26.0/sync_version/index.html
- pyTelegramBotAPI (util: `extract_command`/`extract_arguments`):
  https://pytba.readthedocs.io/en/4.33.0/util.html

## 1. `kick_chat_member` → `ban_chat_member` (+ `unban_chat_member`)

**O que a doc diz**

- Changelog, Bot API 5.3 (2021-06-25): “Renamed the method `kickChatMember`
  to `banChatMember`. The old method name can still be used.” Ou seja: não é
  que parou de funcionar — foi renomeado e o nome antigo segue aceito pela
  API. No pyTelegramBotAPI atual, `kick_chat_member(**kwargs)` ainda existe
  como alias sem documentação própria; o método documentado é
  `ban_chat_member(chat_id, user_id, until_date=None, revoke_messages=None)`.
- Semântica do ban: em supergrupo/canal, o usuário banido **não consegue
  voltar** por link de convite “unless unbanned first”. `until_date` menor
  que 30 s ou maior que 366 dias conta como banimento permanente — portanto
  `until_date` curto **não** serve como “kick”.
- `unbanChatMember`: o usuário não volta automaticamente, mas pode entrar de
  novo por link. Sem `only_if_banned`, o método garante que ao final o
  usuário não é membro (remove até quem ainda está no chat);
  `only_if_banned=True` = “do nothing if the user is not banned”.
- Ambos exigem o bot como administrador com os direitos apropriados
  (`can_restrict_members`: “can restrict, ban or unban chat members”).

**Uso anterior / problema**

- `bot.kick_chat_member(chat_id, user.id)` para quem entra sem `@username`,
  com a mensagem “Configure um @ para jogar” — a intenção é remover
  permitindo voltar depois. Como `kick` = ban, em supergrupo a pessoa ficava
  banida e não conseguia voltar nem depois de configurar o `@`.
- Se o bot não fosse admin, a exceção subia e derrubava o handler (os demais
  membros da mesma mensagem não eram processados).

**Ajuste aplicado** (`BotHandlers._remove_member`)

- `ban_chat_member(chat_id, user_id)` seguido imediatamente de
  `unban_chat_member(chat_id, user_id, only_if_banned=True)` = remoção com
  retorno permitido.
- Falha (ex.: sem permissão de admin) é registrada em log, o handler avisa no
  grupo e continua processando os outros membros.

## 2. `message_handler` / `new_chat_members`

**O que a doc diz**

- pyTelegramBotAPI: `message_handler(commands=None, regexp=None, func=None,
  content_types=None, chat_types=None)`; `content_types` tem padrão
  `['text']` e os handlers são testados na ordem em que foram adicionados.
  Mensagens de serviço têm `content_type` próprio (ex.: `new_chat_members`,
  `left_chat_member`).
- Bot API, campo `Message.new_chat_members`: “New members that were added to
  the group or supergroup and information about them (**the bot itself may be
  one of these members**)”.
- Bots FAQ: todos os bots recebem **todas as mensagens de serviço**,
  independentemente do privacy mode.

**Uso anterior / problema**

- O filtro `content_types=['new_chat_members']` estava correto, mas a lista
  era iterada sem guarda: se o próprio bot (ou outro bot) entrasse, ele era
  tratado como jogador — registrado no storage, ou “removido” se não tivesse
  username.

**Ajuste aplicado**

- Ignora membros com `is_bot=True`; guarda `message.new_chat_members or []`;
  filtro ganha `chat_types=['group', 'supergroup']` (onde o evento ocorre).
- Registro/boas-vindas de humanos: inalterados.

## 3. Comandos com `@bot` em grupo

**O que a doc diz**

- Bots FAQ (privacy mode **ligado**): o bot recebe “commands explicitly meant
  for them (e.g., `/command@this_bot`)” e comandos gerais (ex.: `/start`)
  apenas se foi o último bot a falar no grupo. Com privacy mode **desligado**
  ou bot **admin**, recebe todas as mensagens (exceto de outros bots).
- pyTelegramBotAPI: `telebot.util.extract_command('/help@BotName')` → `'help'`
  e `extract_arguments('/get@botName name')` → `'name'` — o filtro
  `commands=[...]` casa `/comando@Bot` e os argumentos vêm sem o comando.

**Uso anterior / problema**

- O casamento do comando já funcionava, mas os argumentos eram lidos por
  índice fixo de `text.split()` e a menção era o primeiro token começando com
  `@` — frágil e dependente do formato exato da mensagem.

**Ajuste aplicado**

- Novo `_command_args()` usa `telebot.util.extract_arguments` (com fallback
  para versões antigas da lib); `/doar`, `/comprar_escudo`, `/comprar_saldo`
  e `/verificar_pagamento` leem os argumentos dele, e `_extract_mention` só
  procura `@usuario` entre os argumentos (nunca confunde com o `@Bot` do
  sufixo). Testado: `/roubar@MeuBot @alvo`, `/doar@MeuBot 50 @alvo`,
  `/comprar_escudo@MeuBot 1`.

**Não ajustado (nota de integração)**

- Como o filtro ignora o sufixo, se o bot for admin/privacy desligado ele
  também responderia a `/status@OutroBot`. Corrigir exige comparar o sufixo
  com o username do próprio bot (obtido uma vez via `get_me()`); não foi
  feito para não introduzir chamada de API nem estado novo nesta frente.

## 4. `reply_to` / `send_message` / `send_photo` e limites

**O que a doc diz**

- pyTelegramBotAPI: `reply_to(message, text, **kwargs)` é conveniência para
  `send_message(message.chat.id, text, reply_parameters=...)`;
  `send_photo(chat_id, photo, caption=None, ...)`.
- Bot API: `sendMessage.text` = **1–4096 caracteres** após o parse de
  entidades; `sendPhoto.caption` = **0–1024 caracteres**. Texto/caption acima
  disso é recusado pela API (erro 400).
- Bots FAQ (ritmo de envio): evitar mais de 1 mensagem/s no mesmo chat e, em
  grupo, no máximo **20 mensagens/minuto**; acima disso vêm erros 429.
- Sem `parse_mode` (uso atual), o texto vai puro: `@username` com `_` não
  quebra nada. Se um dia usarem MarkdownV2/HTML, será preciso escapar o texto
  dinâmico (usernames, nomes).

**Uso anterior / problema**

- Assinaturas corretas e textos do jogo curtos, mas a caption da foto do PIX
  (`info`, com QR/copia-e-cola) podia passar de 1024 caracteres e fazer o
  `send_photo` falhar sem o usuário receber nada.

**Ajuste aplicado**

- Helpers `_reply_to`, `_send_message` e `_send_photo` dividem textos em
  pedaços de até 4096 (preferindo quebra de linha) e, para caption > 1024,
  enviam a foto com a primeira parte e o restante como mensagens de texto —
  sem perder conteúdo. Falha de envio vira log, não exceção no handler.
- Não há throttling: entrada em massa no grupo gera uma boas-vindas por
  membro e pode esbarrar nos 20/min do grupo (nota de integração).

## 5. Polling e exceções

**O que a doc diz**

- pyTelegramBotAPI: `polling()` está **depreciado desde a 4.1.1** (“Use
  `infinity_polling()` instead”); sem `non_stop`, para na primeira exceção da
  API. `infinity_polling()` “wrap polling with infinite loop and exception
  handling to avoid bot stops polling” e aceita `allowed_updates` (lista
  vazia = todos exceto `chat_member`; se omitido, vale a configuração
  anterior no servidor).
- Bots FAQ: não é possível usar long polling com webhook ativo.
- `TeleBot(..., exception_handler=...)` aceita um `telebot.ExceptionHandler`
  para exceções durante o polling; erros da API sobem como
  `telebot.apihelper.ApiTelegramException`.

**Uso anterior / problema**

- `bot.polling()` puro: qualquer erro da API (rede, 429, permissão) encerrava
  o processo, e o bot recebia todos os tipos de update padrão.

**Ajuste aplicado** (`updat.py`)

- `bot.infinity_polling(allowed_updates=["message"])` — só comandos e
  mensagens de serviço (`new_chat_members` chega como update `message`) são
  usados; logging básico configurado para os erros aparecerem.
- Não foi adicionado `delete_webhook()` automático (mudaria estado no
  servidor): se um webhook tiver sido configurado antes, é preciso removê-lo
  para o polling receber updates.
- Exceções de envio/remoção são tratadas nos handlers (log + continua);
  exceções restantes de handler caem no loop do `infinity_polling`.

## 6. O que foi conferido e estava certo (sem mudança)

- Filtros `commands=[...]` sem a barra (`'status'`, não `'/status'`).
- `content_types=['new_chat_members']` como evento de entrada.
- `reply_to(message, texto)` / `send_message(chat_id, texto)` /
  `send_photo(chat_id, bytes, caption=info)` — assinaturas atuais.
- Nenhum `parse_mode` em uso (nada a escapar).

## Notas de integração

- Não há `requirements.txt` na cópia: vale fixar `pyTelegramBotAPI` (a doc
  consultada é a 4.26.0; `infinity_polling`, `ban_chat_member`,
  `unban_chat_member(only_if_banned=...)` e `extract_arguments` existem nas
  versões 4.x recentes). O ambiente desta frente não tem a lib instalada —
  os testes usam stub de `telebot`.
- Para a remoção funcionar, o bot precisa ser **admin do grupo com
  `can_restrict_members`**; sem isso, agora ele avisa no grupo em vez de
  quebrar.
- Pendências fora do escopo: responder só ao próprio `@Bot` quando admin
  (item 3), throttling de boas-vindas (item 4) e registrar usuário que já
  estava no grupo antes do bot (hoje o cadastro só acontece em
  `new_chat_members`; a mensagem de `/status` sugere enviar mensagem no
  grupo, mas não há handler genérico de texto que cadastre).
