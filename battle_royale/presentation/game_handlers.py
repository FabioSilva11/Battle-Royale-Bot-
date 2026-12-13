"""Handlers de jogo: regras, status, roubo, doação, ranking."""
from battle_royale.domain.ranking import format_top10
from battle_royale.presentation.common import USAGE
from battle_royale.services.identity_service import reply_author, text_mention_user
from battle_royale.utils.parsing import parse_mention, parse_positive_int

class GameHandlersMixin:
    def _register_game_commands(self, cmd):
        @cmd("regras")
        def regras(message, args):
            if args:
                return self._reply(message, USAGE["regras"])
            self._reply(message, self.game.regras_message)

        @cmd("status")
        def status(message, args):
            if args:
                return self._reply(message, USAGE["status"])
            user = self._ensure_user(message)
            if user is None:
                return
            _rescue = getattr(self.game, "claim_daily_rescue", None)
            rescue = _rescue(user) if callable(_rescue) else 0
            try:
                text = self.game.format_status(user, persist=self.storage.upsert)
            except TypeError:
                text = self.game.format_status(user)
            if rescue:
                self.storage.upsert(user)
                text += f"\n🎁 Resgate diário: +{rescue} moedas (saldo estava zerado)."
            text += f"\n🏦 Cofre: {user.cofre} moedas"
            _debt = self.loans.active_debt(user.user_id) if self.loans.available else None
            if _debt is not None:
                _estado = "VENCIDO" if self.loans.has_overdue_debt(user.user_id) else "ativo"
                text += (f"\n💸 Empréstimo {_estado}: deve {_debt.remaining} "
                         f"moedas (débito automático quando o saldo alcançar; "
                         "/emprestimos)")
            _fmt = getattr(getattr(self, "daily_reset", None), "format_next_reset", None)
            if callable(_fmt):
                text += "\n" + _fmt()
            if user.inventario:
                itens = ", ".join(f"{k} x{v}" for k, v in sorted(user.inventario.items()))
                text += f"\n🎒 Inventário: {itens}"
            self._reply(message, text)

        @cmd("roubar")
        def roubar(message, args):
            mention = parse_mention(args[0]) if len(args) == 1 else None
            has_identity = (text_mention_user(message) is not None
                            or reply_author(message) is not None)
            if mention is None and not has_identity:
                return self._reply(message, USAGE["roubar"])
            if len(args) > 1 and text_mention_user(message) is None:
                return self._reply(message, USAGE["roubar"])
            attacker = self._ensure_user(message)
            if attacker is None:
                return
            target = self._find_target(message, mention, actor=attacker)
            if target is None:
                return
            if target.user_id == attacker.user_id:
                return self._reply(message, "Você não pode roubar a si mesmo.")
            snap_a, snap_t = self._snap(attacker), self._snap(target)
            before_a, before_t = attacker.saldo, target.saldo
            attacker, target, msg = self.game.attempt_robbery(attacker, target)
            if attacker.saldo != before_a:
                self._record(attacker, "roubo", attacker.saldo - before_a)
            if target.saldo != before_t:
                self._record(target, "roubo", target.saldo - before_t)
            self._persist_if_changed([(snap_a, attacker), (snap_t, target)])
            if attacker.user_id in (target.vingancas_disponiveis or []):
                msg += ("\n⚔️ " + (target.user_name or str(target.user_id)) +
                        " ganhou 1 contra-ataque: /vinganca contra você, válido até a meia-noite.")
            self._reply(message, msg)

        def _vinganca(message, args):
            mention = parse_mention(args[0]) if len(args) == 1 else None
            has_identity = (text_mention_user(message) is not None
                            or reply_author(message) is not None)
            if mention is None and not has_identity:
                return self._reply(message, USAGE["vinganca"])
            if len(args) > 1 and text_mention_user(message) is None:
                return self._reply(message, USAGE["vinganca"])
            attacker = self._ensure_user(message)
            if attacker is None:
                return
            target = self._find_target(message, mention, actor=attacker)
            if target is None:
                return
            if target.user_id == attacker.user_id:
                return self._reply(message, "Você não pode se vingar de si mesmo.")
            snap_a, snap_t = self._snap(attacker), self._snap(target)
            before_a, before_t = attacker.saldo, target.saldo
            attacker, target, msg = self.game.attempt_robbery(
                attacker, target, revenge=True)
            if attacker.saldo != before_a:
                self._record(attacker, "vinganca", attacker.saldo - before_a)
            if target.saldo != before_t:
                self._record(target, "vinganca", target.saldo - before_t)
            self._persist_if_changed([(snap_a, attacker), (snap_t, target)])
            self._reply(message, "⚔️ Vingança: " + msg)

        @cmd("vinganca")
        def vinganca(message, args):
            _vinganca(message, args)

        @cmd("contra_ataque")
        def contra_ataque(message, args):
            _vinganca(message, args)

        @cmd("doar")
        def doar(message, args):
            amount = None
            mention = None
            extras = 0
            for token in args:
                if amount is None and parse_positive_int(token, 999_999_999_999) is not None:
                    amount = parse_positive_int(token, 999_999_999_999)
                elif mention is None and parse_mention(token) is not None:
                    mention = parse_mention(token)
                else:
                    extras += 1
            has_identity = (text_mention_user(message) is not None
                            or reply_author(message) is not None)
            if amount is None or (mention is None and not has_identity):
                return self._reply(message, USAGE["doar"])
            if extras and text_mention_user(message) is None:
                return self._reply(message, USAGE["doar"])
            donor = self._ensure_user(message)
            if donor is None:
                return
            block = self._debt_block(donor, "doar")
            if block:
                return self._reply(message, block)
            target = self._find_target(message, mention, actor=donor)
            if target is None:
                return
            if target.user_id == donor.user_id:
                return self._reply(message, "Você não pode doar para si mesmo.")
            snap_d, snap_t = self._snap(donor), self._snap(target)
            before = donor.saldo
            donor, target, msg = self.game.donate(donor, target, amount)
            if donor.saldo != before:
                self._record(donor, "doacao", donor.saldo - before)
                self._record(target, "doacao", amount)
            self._persist_if_changed([(snap_d, donor), (snap_t, target)])
            self._reply(message, msg)

        @cmd("top10")
        def top10(message, args):
            if args:
                return self._reply(message, USAGE["top10"])
            if self._ensure_user(message) is None:
                return
            users = list(self.storage.all_users().values())
            debts = self.loans.debts_by_user() if self.loans.available else {}
            self._reply(message, format_top10(users, self._chat_id(message),
                                              debts=debts))
