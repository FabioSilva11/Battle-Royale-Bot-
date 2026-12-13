"""QA ponta a ponta integrado (frente 20, comportamento corrigido).

Exercita serviços reais localmente, sem rede. Uso:
    python3 -m tools.qa_harness   (exit 0 = tudo PASS)
"""
from __future__ import annotations

import random
import sys
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from battle_royale.data.state_store import JsonStateStore
from battle_royale.data.user_repository import UserStorage
from battle_royale.domain.user import User
from battle_royale.services.admin_service import AdminService
from battle_royale.services.daily_reset_service import DailyResetService
from battle_royale.services.game_service import GameService
from battle_royale.services.payment_service import DISABLED_MESSAGE, PaymentService
from battle_royale.services.raffle_service import DailyRaffle
from battle_royale.presentation.common import chat_scope_error
from battle_royale.services.identity_service import resolve_target
from battle_royale.services.loan_service import LoanService
from battle_royale.services.roulette_service import RouletteService, RouletteState
from battle_royale.services.shop_service import ShopService
from battle_royale.services.treasury_service import execute_withdrawal, quote_withdrawal


def _user(uid, saldo=100, escudo=1, group=-1001, roubos=5):
    return User(group, uid, f"U{uid}", None, f"user{uid}",
                saldo=saldo, escudo=escudo, roubos=roubos)


def run_all():
    results = []

    def check(name, condition, detail=""):
        results.append({"status": "PASS" if condition else "FALHA",
                        "name": name, "detail": str(detail)})

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        storage = UserStorage(str(base / "usuarios.json"))
        storage.upsert_many([_user(1, 500), _user(2, 200, escudo=0),
                             _user(3, 50, group=-1002)])
        check("cadastro/persistência", storage.get(1).saldo == 500)
        check("isolamento por grupo-casa",
              storage.get_by_username("user3", group_id=-1001) is None)

        game = GameService(rng=random.Random(42))
        a, b = _user(1, 500, escudo=0), _user(2, 200, escudo=0)
        a, b, msg = game.attempt_robbery(a, b)
        check("roubo sem escudo conserva moedas (nunca garantido)",
              a.saldo + b.saldo == 700, msg)
        breaks = blocked = 0
        for _ in range(500):
            x, y = _user(1, 100, escudo=0), _user(2, 100, escudo=1)
            x, y, m = game.attempt_robbery(x, y)
            breaks += "QUEBROU" in m
            blocked += "bloqueado" in m
            assert y.escudo == 0 and x.saldo + y.saldo == 200
        check("escudo: quebra ~20% / bloqueio ~80%, consome 1 nos dois",
              60 <= breaks <= 140 and breaks + blocked == 500, f"{breaks}/500")

        donor, target = _user(1, 500), _user(2, 0, escudo=0)
        for _ in range(3):
            donor, target, m = game.donate(donor, target, 10)
        check("doação: máx. 2 recebimentos e 100 moedas/dia",
              target.saldo == 20 and donor.saldo == 480, m)

        shop = ShopService()
        buyer = _user(1, 500)
        prep = shop.prepare_purchase(buyer, "escudo", 1)
        done = shop.confirm_purchase(buyer, prep.token)
        check("loja: compra em 2 etapas debita e entrega",
              done.ok and buyer.saldo == 450 and buyer.escudo == 2, done.message)
        check("loja sem chance_extra (ataques 5/dia p/ todos)",
              shop.buy(buyer, "chance_extra", 1).code == "unknown_item")

        admin = AdminService(admin_ids={99})
        check("admin: não-admin negado",
              not admin.set_robbery_success_percent(1, 70)[0])
        check("admin: roubo/quebra/ataques configuráveis com limites",
              admin.set_robbery_success_percent(99, 50)[0]
              and admin.set_shield_break_percent(99, 20)[0]
              and admin.set_attacks_per_day(99, 5)[0]
              and not admin.set_robbery_success_percent(99, 100)[0])

        raffle = DailyRaffle(prize=50)
        raffle.enter(-1001, 1)
        raffle.enter(-1001, 2)
        drawn = raffle.draw_by_admin(-1001, 99, True)
        check("sorteio diário gratuito com vencedor",
              getattr(drawn, "winner_id", None) in (1, 2), drawn)

        roulette = RouletteService(rng=random.Random(5))
        player, state = _user(1, 500), RouletteState(user_id=1, group_id=-1001)
        for _ in range(4):
            last = roulette.spin(player, state)
        check("roleta: máximo 3 giros/dia, 4º recusado sem cobrança",
              state.spins_today == 3 and not last.ok, last.message)

        saver = _user(1, 100)
        receipt = execute_withdrawal(saver, admin, quote_withdrawal(100, saldo=saver.saldo))
        check("saque interno: taxa 10% virtual p/ tesouro, 90 no cofre",
              saver.cofre == 90 and admin.treasury == 10, receipt)

        reset = DailyResetService(storage, JsonStateStore(str(base / "reset.json")))
        moment = datetime(2026, 12, 13, 4, 0, tzinfo=timezone.utc)  # 00:00 BV
        first, second = reset.apply_if_due(moment), reset.apply_if_due(moment)
        check("reset diário idempotente 00:00 America/Boa_Vista",
              first["applied"] and not second["applied"]
              and storage.get(1).roubos == 5, first)

        # Empréstimo com juros + débito automático (arquivo separado).
        loan_storage = UserStorage(str(base / "emprestimos.json"))
        loan_storage.upsert_many([_user(1, 500), _user(2, 0, escudo=0)])
        loans = LoanService(loan_storage)
        offer = loans.create_offer(1, 2, 100, 10)
        accepted = loans.accept(2)
        debtor = loan_storage.get(2)
        debtor.saldo += 10
        loan_storage.upsert(debtor)
        events = loans.auto_debit_all()
        check("empréstimo: débito automático quita quando saldo alcança",
              offer.ok and accepted.ok and len(events) == 1
              and loan_storage.get(1).saldo == 510
              and loan_storage.get(2).saldo == 0
              and loans.auto_debit_all() == [], events)

        # Identidade imutável + matriz grupo/privado.
        from types import SimpleNamespace as NS
        renamed = NS(id=2, username="novo_nome", first_name="Novo",
                     last_name=None, is_bot=False)
        msg = NS(text="/roubar Novo", entities=[NS(type="text_mention", user=renamed)],
                 reply_to_message=None)
        found = resolve_target(loan_storage, msg, None, -1001)
        check("identidade: text_mention acha pelo user_id após troca de nome",
              found is not None and found.user_id == 2
              and found.user_name == "novo_nome", found)
        check("matriz: batalha no grupo, financeiro no privado",
              chat_scope_error("roubar", "private") is not None
              and chat_scope_error("loja", "group") is not None
              and chat_scope_error("loja", "private") is None
              and chat_scope_error("top10", "supergroup") is None
              and chat_scope_error("status", None) is None)

        payments = PaymentService()
        check("pagamento real desativado (sem crédito/replay)",
              "desativada" in DISABLED_MESSAGE
              and payments.check_payment_status("x")[1] is False)

        (base / "usuarios.json").write_text("{corrompido", encoding="utf-8")
        recovered = UserStorage(str(base / "usuarios.json"))
        check("JSON corrompido recupera do backup, não apaga jogadores",
              recovered.get(1) is not None)

        def bump():
            for _ in range(50):
                recovered.transact_users(
                    lambda users: users["1"].__setattr__("saldo", users["1"].saldo + 1))
        threads = [threading.Thread(target=bump) for _ in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        check("concorrência sem lost update",
              recovered.get(1).saldo == 500 + 200, recovered.get(1).saldo)
    return results


def main() -> int:
    results = run_all()
    for r in results:
        print(f"{r['status']:5} {r['name']} :: {r['detail']}")
    passed = sum(r["status"] == "PASS" for r in results)
    print(f"\nResumo: PASS={passed}/{len(results)}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
