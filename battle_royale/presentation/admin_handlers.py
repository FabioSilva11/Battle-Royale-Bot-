"""Handlers do administrador e dos comandos de pagamento desativados."""
from battle_royale.presentation.common import USAGE
from battle_royale.services.payment_service import DISABLED_MESSAGE
from battle_royale.utils.parsing import parse_positive_int

class AdminHandlersMixin:
    def _register_admin_commands(self, cmd):
        @cmd("admin")
        def admin_cmd(message, args):
            user = self._ensure_user(message)
            if user is None:
                return
            if not self.admin.is_admin(user.user_id):
                return self._reply(message, "Somente o administrador pode usar /admin.")
            sub = args[0].lower() if args else "relatorio"
            if sub == "roubo" and len(args) == 2:
                percent = parse_positive_int(args[1], 100)
                if percent is None:
                    return self._reply(message, "Uso: /admin roubo <10-90> (chance % de sucesso sem escudo)")
                ok, msg = self.admin.set_robbery_success_percent(user.user_id, percent)
                if ok:
                    _set_prob = getattr(self.game, "set_robbery_success_probability", None)
                    if callable(_set_prob):
                        _set_prob(percent / 100)
                    self._save_admin()
                return self._reply(message, msg)
            if sub == "ataques" and len(args) == 2:
                value = parse_positive_int(args[1], 20)
                if value is None:
                    return self._reply(message, "Uso: /admin ataques <1-20> (padrão 5/dia)")
                ok, msg = self.admin.set_attacks_per_day(user.user_id, value)
                if ok:
                    self.game.base_roubos = value
                    self.daily_reset.base_roubos = value
                    self._save_admin()
                return self._reply(message, msg)
            if sub in ("teto_reset", "teto_sorteio") and len(args) == 2:
                value = parse_positive_int(args[1], 5)
                if value is None:
                    return self._reply(message, "Uso: /admin teto_reset <0-3> | /admin teto_sorteio <0-5>")
                kind = "reset_ataques" if sub == "teto_reset" else "participacao_extra"
                ok, msg = self.admin.set_daily_cap(user.user_id, kind, value)
                if ok:
                    self.shop.attacks_reset_cap = self.admin.attacks_reset_cap
                    self.shop.raffle_extra_cap = self.admin.raffle_extra_cap
                    self._save_admin()
                return self._reply(message, msg)
            if sub == "juros" and len(args) == 2:
                percent = parse_positive_int(args[1], 100)
                if percent is None and args[1] != "0":
                    return self._reply(message, "Uso: /admin juros <0-30> (teto de juros do empréstimo)")
                ok, msg = self.admin.set_loan_max_interest_percent(
                    user.user_id, percent if percent is not None else 0)
                if ok:
                    self._save_admin()
                return self._reply(message, msg)
            if sub == "escudo" and len(args) == 2:
                percent = parse_positive_int(args[1], 100)
                if percent is None:
                    return self._reply(message, "Uso: /admin escudo <5-80> (chance % de quebrar escudo e roubar)")
                ok, msg = self.admin.set_shield_break_percent(user.user_id, percent)
                if ok:
                    _set_break = getattr(self.game, "set_shield_break_probability", None)
                    if callable(_set_break):
                        _set_break(percent / 100)
                    self._save_admin()
                return self._reply(message, msg)
            if sub == "reset" and len(args) <= 3:
                if len(args) == 1:
                    return self._reply(message, self.daily_reset.format_next_reset() +
                                       f"\nÚltimo reset aplicado: {self.daily_reset.last_reset_date or 'nenhum'}."
                                       "\nConfigurar: /admin reset HH:MM [fuso] (ex.: /admin reset 00:00 America/Boa_Vista)")
                try:
                    self.daily_reset.set_schedule(args[1], args[2] if len(args) == 3 else None)
                except ValueError as exc:
                    return self._reply(message, str(exc))
                return self._reply(message, "Reset diário reconfigurado. " +
                                   self.daily_reset.format_next_reset())
            if sub == "relatorio" and len(args) <= 1:
                ok, text = self.admin.format_report(user.user_id)
                return self._reply(message, text)
            if sub == "preco" and len(args) == 3:
                price = parse_positive_int(args[2], 1_000_000)
                if price is None or args[1].lower() not in self.shop.catalog:
                    return self._reply(message, "Uso: /admin preco <item da loja> <valor>")
                ok, msg = self.admin.set_price(user.user_id, args[1].lower(), price)
                if ok:
                    self.shop.set_price(args[1].lower(), price)
                    self._save_admin()
                return self._reply(message, msg)
            if sub in ("banir", "desbanir") and len(args) >= 2:
                target_id = parse_positive_int(args[1], 999_999_999_999)
                if target_id is None:
                    return self._reply(message, USAGE["admin"])
                if sub == "banir":
                    ok, msg = self.admin.ban(user.user_id, target_id, " ".join(args[2:]))
                else:
                    ok, msg = self.admin.unban(user.user_id, target_id)
                if ok:
                    target = self.storage.get(target_id)
                    if target is not None:
                        target.banned = sub == "banir"
                        self.storage.upsert(target)
                    self._save_admin()
                return self._reply(message, msg)
            if sub == "auditoria" and len(args) <= 2:
                limit = parse_positive_int(args[1], 50) if len(args) == 2 else 10
                if limit is None:
                    return self._reply(message, USAGE["admin"])
                ok, entries = self.admin.audit_entries(user.user_id)
                if not ok:
                    return self._reply(message, str(entries))
                lines = ["🧾 Auditoria do admin:"]
                for e in list(entries)[-limit:]:
                    lines.append(f"- {e.get('quando')} {e.get('quem')} {e.get('acao')} "
                                 f"alvo={e.get('alvo')} {e.get('antes')}->{e.get('depois')} "
                                 f"({e.get('resultado')})")
                return self._reply(message, "\n".join(lines) if len(lines) > 1
                                   else "Auditoria vazia.")
            self._reply(message, USAGE["admin"])

        @cmd("comprar_saldo")
        def comprar_saldo(message, args):
            self._reply(message, DISABLED_MESSAGE)

        @cmd("verificar_pagamento")
        def verificar_pagamento(message, args):
            self._reply(message, DISABLED_MESSAGE)
