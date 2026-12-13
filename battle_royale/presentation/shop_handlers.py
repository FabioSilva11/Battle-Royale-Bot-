"""Handlers da loja: catálogo, compra com confirmação, inventário, histórico."""
from battle_royale.presentation.common import USAGE
from battle_royale.utils.parsing import parse_positive_int

class ShopHandlersMixin:
    def _register_shop_commands(self, cmd):
        @cmd("loja")
        def loja(message, args):
            if args:
                return self._reply(message, USAGE["loja"])
            if self._ensure_user(message) is None:
                return
            self._reply(message, self.shop.catalog_text() +
                        "\nComprar: /comprar <item> [quantidade], depois /confirmar <codigo>."
                        "\nMoedas são virtuais: não há compra com dinheiro real.")

        @cmd("comprar")
        def comprar(message, args):
            if len(args) not in (1, 2):
                return self._reply(message, USAGE["comprar"])
            qty = parse_positive_int(args[1], 10) if len(args) == 2 else 1
            if qty is None:
                return self._reply(message, USAGE["comprar"])
            user = self._ensure_user(message)
            if user is None:
                return
            block = self._debt_block(user, "comprar")
            if block:
                return self._reply(message, block)
            result = self.shop.prepare_purchase(user, args[0].lower(), qty)
            if not result.ok:
                return self._reply(message, result.message)
            self._reply(message, f"{result.message}\nPara confirmar: /confirmar {result.token} "
                                 f"(expira em 2 min) ou /cancelar_compra {result.token}.")

        @cmd("confirmar")
        def confirmar(message, args):
            if len(args) != 1:
                return self._reply(message, USAGE["confirmar"])
            user = self._ensure_user(message)
            if user is None:
                return
            block = self._debt_block(user, "comprar")
            if block:
                return self._reply(message, block)
            result = self.shop.confirm_purchase(user, args[0])
            if result.ok:
                self.admin.credit_tax(int(getattr(result, "total", 0) or 0))
                self._save_admin()
                self.storage.upsert(user)
            self._reply(message, result.message)

        @cmd("cancelar_compra")
        def cancelar(message, args):
            if len(args) != 1:
                return self._reply(message, USAGE["cancelar_compra"])
            user = self._ensure_user(message)
            if user is None:
                return
            result = self.shop.cancel_purchase(user, args[0])
            self._reply(message, result.message)

        @cmd("comprar_escudo")
        def comprar_escudo(message, args):
            qty = parse_positive_int(args[0], 10) if len(args) == 1 else None
            if qty is None:
                return self._reply(message, USAGE["comprar_escudo"])
            user = self._ensure_user(message)
            if user is None:
                return
            block = self._debt_block(user, "comprar")
            if block:
                return self._reply(message, block)
            snap = self._snap(user)
            user, msg = self.shop.buy_shield(user, qty)
            self._persist_if_changed([(snap, user)])
            self._reply(message, msg)

        @cmd("inventario")
        def inventario(message, args):
            if args:
                return self._reply(message, USAGE["inventario"])
            user = self._ensure_user(message)
            if user is None:
                return
            self._reply(message, self.shop.inventory_text(user))

        @cmd("historico")
        def historico(message, args):
            limit = parse_positive_int(args[0], 50) if len(args) == 1 else 10
            if len(args) > 1 or limit is None:
                return self._reply(message, USAGE["historico"])
            user = self._ensure_user(message)
            if user is None:
                return
            txs = list(user.transacoes)[-limit:]
            if not txs:
                return self._reply(message, "Nenhuma transação ainda.")
            lines = ["🧾 Histórico (moedas virtuais):"]
            for tx in reversed(txs):
                lines.append(f"- {tx.get('tipo', '?')}: {tx.get('valor', tx.get('total', 0))} "
                             f"(saldo depois: {tx.get('saldo_depois', '?')})")
            self._reply(message, "\n".join(lines))
