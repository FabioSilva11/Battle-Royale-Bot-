"""Handlers de empréstimo entre jogadores (juros + débito automático).

/emprestar e /emprestimos funcionam no grupo e no privado; aceitar,
recusar e pagar são financeiro: só no privado do bot (matriz em
presentation/common.py). Alvo resolvido por identidade imutável
(text_mention/reply/@ atual) dentro do grupo-casa do credor.
"""
import re

from battle_royale.presentation.common import USAGE
from battle_royale.services.identity_service import text_mention_user, reply_author
from battle_royale.utils.parsing import parse_mention, parse_positive_int

_PERCENT_RE = re.compile(r"^(\d{1,3})%?$")


def _parse_percent(token):
    match = _PERCENT_RE.match(str(token or "").strip())
    return int(match.group(1)) if match else None


class LoanHandlersMixin:
    def _register_loan_commands(self, cmd):
        @cmd("emprestar")
        def emprestar(message, args):
            # /emprestar <valor> @usuario [juros%] | reply/text_mention
            amount = None
            percent = None
            mention = None
            for token in args:
                if amount is None and parse_positive_int(token, 1_000_000) is not None \
                        and not token.endswith("%"):
                    amount = parse_positive_int(token, 1_000_000)
                elif percent is None and _parse_percent(token) is not None \
                        and (token.endswith("%") or mention is not None
                             or text_mention_user(message) is not None
                             or reply_author(message) is not None):
                    percent = _parse_percent(token)
                elif mention is None and parse_mention(token) is not None:
                    mention = parse_mention(token)
                elif text_mention_user(message) is not None:
                    continue  # nome exibido da menção (pode ter espaços)
                else:
                    return self._reply(message, USAGE["emprestar"])
            if amount is None:
                return self._reply(message, USAGE["emprestar"])
            creditor = self._ensure_user(message)
            if creditor is None:
                return
            target = self._find_target(message, mention, actor=creditor)
            if target is None:
                return
            if target.user_id == creditor.user_id:
                return self._reply(message, "Você não pode emprestar para si mesmo.")
            result = self.loans.create_offer(
                creditor.user_id, target.user_id, amount, percent)
            self._reply(message, result.message)
            if result.ok:
                self._notify_private(
                    target.user_id,
                    f"💸 {creditor.user_name or creditor.user_id} quer te "
                    f"emprestar {amount} moedas com "
                    f"{result.loan.interest_percent}% de juros "
                    f"(devido {result.loan.total_due}, código {result.loan.id}). "
                    "Aceite/recuse aqui no privado: /aceitar_emprestimo ou "
                    "/recusar_emprestimo. Oferta expira em 24h.")

        @cmd("emprestimos")
        def emprestimos(message, args):
            if args:
                return self._reply(message, USAGE["emprestimos"])
            user = self._ensure_user(message)
            if user is None:
                return
            self._reply(message, self.loans.format_loans(user.user_id))

        @cmd("aceitar_emprestimo")
        def aceitar(message, args):
            if len(args) > 1:
                return self._reply(message, USAGE["aceitar_emprestimo"])
            user = self._ensure_user(message)
            if user is None:
                return
            result = self.loans.accept(user.user_id, args[0] if args else None)
            self._reply(message, result.message)
            self._notify_loan_events(result.events, message)

        @cmd("recusar_emprestimo")
        def recusar(message, args):
            if len(args) > 1:
                return self._reply(message, USAGE["recusar_emprestimo"])
            user = self._ensure_user(message)
            if user is None:
                return
            result = self.loans.refuse(user.user_id, args[0] if args else None)
            self._reply(message, result.message)

        @cmd("pagar_emprestimo")
        def pagar(message, args):
            amount = None
            if len(args) == 1:
                amount = parse_positive_int(args[0], 1_000_000)
                if amount is None:
                    return self._reply(message, USAGE["pagar_emprestimo"])
            elif len(args) > 1:
                return self._reply(message, USAGE["pagar_emprestimo"])
            user = self._ensure_user(message)
            if user is None:
                return
            result = self.loans.pay(user.user_id, amount)
            self._reply(message, result.message)
            self._notify_loan_events(result.events, message)
