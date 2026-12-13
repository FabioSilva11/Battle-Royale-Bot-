"""Handlers de economia: sorteio diário, roleta, saque p/ cofre (taxa 10% virtual)."""
import battle_royale.core.config as _config
from battle_royale.presentation.common import USAGE
from battle_royale.services.roulette_service import RouletteState, format_prize_table
from battle_royale.services.treasury_service import FeeError, execute_withdrawal, format_quote, format_receipt, quote_withdrawal
from battle_royale.utils.parsing import parse_positive_int

class EconomyHandlersMixin:
    def _raffle_group_id(self, message, user):
        chat_type = getattr(getattr(message, "chat", None), "type", None)
        if chat_type == "private":
            return getattr(user, "group_id", None)
        return self._chat_id(message)

    def _register_economy_commands(self, cmd):
        @cmd("sorteio")
        def sorteio(message, args):
            if args:
                return self._reply(message, USAGE["sorteio"])
            if not _config.RAFFLE_ENABLED:
                return self._reply(message, "Sorteio diário desativado.")
            user = self._ensure_user(message)
            if user is None:
                return
            result = self.raffle.enter(self._raffle_group_id(message, user), user.user_id)
            self._save_raffle()
            if result.ok:
                user.raffle_last_date = result.day
                self.storage.upsert(user)
                self._reply(message, f"🎲 Você entrou grátis no sorteio de hoje "
                                     f"({result.participants} participante(s), prêmio de "
                                     f"{_config.RAFFLE_PRIZE} moedas virtuais). "
                                     "Resultado à meia-noite ou com /sortear do admin.")
            elif result.reason == "already_entered" and int(getattr(user, "sorteio_extras", 0)) > 0:
                extra = self.raffle.enter(self._raffle_group_id(message, user), user.user_id, extra=True)
                self._save_raffle()
                if extra.ok:
                    user.sorteio_extras -= 1
                    self.storage.upsert(user)
                    self._reply(message, "🎲 Participação EXTRA registrada no sorteio de hoje "
                                         f"({extra.participants} participação(ões) no total).")
                else:
                    self._reply(message, "Não foi possível usar a participação extra.")
            elif result.reason == "already_entered":
                self._reply(message, "Você já está no sorteio de hoje (1 grátis/dia). "
                                     "Extras: /comprar participacao_extra (teto 2/dia).")
            elif result.reason == "raffle_closed":
                self._reply(message, "O sorteio de hoje já foi encerrado. Volte amanhã!")
            else:
                self._reply(message, "Não foi possível entrar no sorteio.")

        @cmd("sorteio_status")
        def sorteio_status(message, args):
            if args:
                return self._reply(message, USAGE["sorteio_status"])
            user = self._ensure_user(message)
            if user is None:
                return
            participants = self.raffle.participants(
                self._raffle_group_id(message, user))
            self._reply(message, f"🎲 Sorteio de hoje: {len(participants)} participante(s), "
                                 f"prêmio de {_config.RAFFLE_PRIZE} moedas virtuais, "
                                 "entrada gratuita com /sorteio.")

        @cmd("sortear")
        def sortear(message, args):
            if args:
                return self._reply(message, USAGE["sortear"])
            user = self._ensure_user(message)
            if user is None:
                return
            if not self.admin.is_admin(user.user_id):
                return self._reply(message, "Somente o administrador pode sortear.")
            result = self.raffle.draw_by_admin(
                self._raffle_group_id(message, user), user.user_id, is_admin=True)
            self._save_raffle()
            winner_id = getattr(result, "winner_id", None)
            prize = getattr(result, "prize_to_credit", 0) or 0
            if winner_id and prize > 0:
                winner = self.storage.get(winner_id)
                if winner is not None:
                    self.admin.spend_treasury(prize)  # prêmio financiado pelo tesouro
                    winner.saldo += prize
                    self._record(winner, "sorteio", prize)
                    self.storage.upsert(winner)
            if result.reason == "no_participants":
                self._reply(message, "Sorteio encerrado sem participantes: nenhum prêmio.")
            elif winner_id:
                self._reply(message, f"🎲 Sorteio realizado! Vencedor: user_id {winner_id} "
                                     f"(+{prize} moedas virtuais). Seed verificável: {result.seed}")
            else:
                self._reply(message, f"Sorteio não realizado ({result.reason}).")

        @cmd("roleta")
        def roleta(message, args):
            if args and args != ["tabela"]:
                return self._reply(message, USAGE["roleta"])
            if not _config.ROULETTE_ENABLED:
                return self._reply(message, "Roleta desativada.")
            user = self._ensure_user(message)
            if user is None:
                return
            if args != ["tabela"]:
                block = self._debt_block(user, "roleta")
                if block:
                    return self._reply(message, block)
            if args == ["tabela"]:
                return self._reply(message, format_prize_table(
                    cost=self.roulette.cost, prizes=self.roulette.prizes))
            state = RouletteState.from_dict({
                "user_id": user.user_id,
                "roleta_data": user.roleta_data,
                "roleta_giros_hoje": user.roleta_giros_hoje,
                "roleta_total_giros": user.roleta_total_giros,
                "roleta_total_apostado": user.roleta_total_apostado,
                "roleta_total_ganho": user.roleta_total_ganho,
                "roleta_historico": user.roleta_historico,
            })
            before = user.saldo
            result = self.roulette.spin(user, state)
            data = state.to_dict()
            user.roleta_data = data.get("roleta_data")
            user.roleta_giros_hoje = data.get("roleta_giros_hoje", 0)
            user.roleta_total_giros = data.get("roleta_total_giros", 0)
            user.roleta_total_apostado = data.get("roleta_total_apostado", 0)
            user.roleta_total_ganho = data.get("roleta_total_ganho", 0)
            user.roleta_historico = data.get("roleta_historico", [])
            if getattr(result, "ok", False):
                # Prêmio financiado pelo tesouro (taxas); custo alimenta o tesouro.
                self.admin.spend_treasury(int(getattr(result, "prize_coins", 0) or 0))
                self.admin.credit_tax(int(getattr(result, "cost_charged", 0) or 0))
                self._save_admin()
            if user.saldo != before:
                self._record(user, "roleta", user.saldo - before)
            self.storage.upsert(user)
            self._reply(message, result.message)

        @cmd("sacar")
        def sacar(message, args):
            amount = parse_positive_int(args[0], 999_999_999) if len(args) == 1 else None
            if amount is None:
                return self._reply(message, USAGE["sacar"])
            user = self._ensure_user(message)
            if user is None:
                return
            block = self._debt_block(user, "sacar")
            if block:
                return self._reply(message, block)
            try:
                quote = quote_withdrawal(amount, saldo=user.saldo)
            except FeeError as exc:
                return self._reply(message, str(exc))
            self._pending_withdrawals[user.user_id] = quote
            self._reply(message, format_quote(quote) +
                        "\nPara confirmar: /confirmar_saque")

        @cmd("confirmar_saque")
        def confirmar_saque(message, args):
            if args:
                return self._reply(message, USAGE["confirmar_saque"])
            user = self._ensure_user(message)
            if user is None:
                return
            quote = self._pending_withdrawals.pop(user.user_id, None)
            if quote is None:
                return self._reply(message, "Nenhum saque pendente. Use /sacar <valor> primeiro.")
            try:
                receipt = execute_withdrawal(user, self.admin, quote)
            except FeeError as exc:
                return self._reply(message, str(exc))
            self._record(user, "saque_cofre", -quote.gross,
                         f"taxa {quote.fee} p/ tesouro, líquido {quote.net} no cofre")
            self.storage.upsert(user)
            self._save_admin()
            self._reply(message, format_receipt(receipt))

        @cmd("retirar_cofre")
        def retirar_cofre(message, args):
            amount = parse_positive_int(args[0], 999_999_999) if len(args) == 1 else None
            if amount is None:
                return self._reply(message, USAGE["retirar_cofre"])
            user = self._ensure_user(message)
            if user is None:
                return
            block = self._debt_block(user, "retirar_cofre")
            if block:
                return self._reply(message, block)
            if amount > user.cofre:
                return self._reply(message, f"Cofre insuficiente: você tem {user.cofre} moedas no cofre.")
            user.cofre -= amount
            user.saldo += amount
            self._record(user, "retirar_cofre", amount)
            self.storage.upsert(user)
            self._reply(message, f"Retirado do cofre: {amount} moedas. Saldo: {user.saldo}, cofre: {user.cofre}.")
