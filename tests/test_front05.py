"""Frente 5 — doação e limite diário de recebimentos (2/dia UTC).

Rodar: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_front05 -v
Sem rede, sem dinheiro real: só GameService.donate com relógio injetado.
"""

import copy
import unittest
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from battle_royale.services.game_service import MAX_DONATIONS_PER_DAY, GameService
from battle_royale.domain.user import User

UTC = timezone.utc
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
TODAY = "2026-12-13"


def make_user(user_id, saldo=100, **kw):
    return User(
        group_id=None,
        user_id=user_id,
        nome=None,
        sobrenome=None,
        user_name=f"u{user_id}",
        saldo=saldo,
        **kw,
    )


def snapshot(*users):
    return [copy.deepcopy(asdict(u)) for u in users]


class DonateTestCase(unittest.TestCase):
    def setUp(self):
        self.game = GameService()

    def donate(self, donor, target, amount, now=NOW):
        return self.game.donate(donor, target, amount, now=now)


class TestSuccessAndConservation(DonateTestCase):
    def test_success_moves_exact_amount_and_counts_one(self):
        donor, target = make_user(1, 100), make_user(2, 30)
        total_before = donor.saldo + target.saldo
        d, t, msg = self.donate(donor, target, 40)
        self.assertIs(d, donor)
        self.assertIs(t, target)
        self.assertEqual((donor.saldo, target.saldo), (60, 70))
        self.assertEqual(donor.saldo + target.saldo, total_before)
        self.assertEqual(target.recebimentos_hoje, 1)
        self.assertEqual(target.recebimentos_data, TODAY)
        self.assertIn("40 moedas", msg)

    def test_minimum_one_and_exact_balance(self):
        donor, target = make_user(1, 50), make_user(2, 0)
        self.donate(donor, target, 1)
        self.assertEqual((donor.saldo, target.saldo), (49, 1))
        _, _, msg = self.donate(donor, target, 49)  # saldo exato: zera o doador
        self.assertIn("Doação realizada", msg)
        self.assertEqual((donor.saldo, target.saldo), (0, 50))
        self.assertEqual(target.recebimentos_hoje, 2)

    def test_huge_amount_blocked_by_daily_value_cap(self):
        # Integração (frente 17): teto de 100 moedas recebidas/dia anti alt-farm.
        amount = 10**30
        donor, target = make_user(1, amount), make_user(2, 7)
        _, _, msg = self.donate(donor, target, amount)
        self.assertIn("limite", msg)
        self.assertEqual((donor.saldo, target.saldo), (amount, 7))

    def test_no_donor_daily_limit_only_recipient(self):
        donor = make_user(1, 1000)
        for uid in (2, 3, 4, 5):  # doador doa 4x no dia, p/ alvos distintos
            _, _, msg = self.donate(donor, make_user(uid, 0), 10)
            self.assertIn("Doação realizada", msg)
        self.assertEqual(donor.saldo, 960)

    def test_default_clock_smoke(self):
        donor, target = make_user(1, 100), make_user(2, 0)
        before = datetime.now(UTC).date().isoformat()
        _, _, msg = self.game.donate(donor, target, 10)  # sem injeção
        after = datetime.now(UTC).date().isoformat()
        self.assertIn("Doação realizada", msg)
        self.assertIn(target.recebimentos_data, {before, after})


class TestValidationNoMutation(DonateTestCase):
    def test_non_int_amounts_rejected_without_mutation_or_exception(self):
        for amount in (True, False, 10.0, 10.5, "10", None, Decimal(10), [10]):
            with self.subTest(amount=repr(amount)):
                donor, target = make_user(1, 100), make_user(2, 100)
                before = snapshot(donor, target)
                _, _, msg = self.donate(donor, target, amount)
                self.assertEqual(msg, "Informe um valor inteiro positivo para doar.")
                self.assertEqual(snapshot(donor, target), before)

    def test_zero_and_negative_amounts_rejected_without_mutation(self):
        for amount in (0, -1, -(10**30)):
            with self.subTest(amount=amount):
                donor, target = make_user(1, 100), make_user(2, 100)
                before = snapshot(donor, target)
                _, _, msg = self.donate(donor, target, amount)
                self.assertEqual(msg, "Informe um valor positivo para doar.")
                self.assertEqual(snapshot(donor, target), before)

    def test_self_donation_rejected_without_mutation(self):
        donor = make_user(1, 100)
        same_id_other_object = make_user(1, 100)
        for target in (donor, same_id_other_object):
            before = snapshot(donor, target)
            _, _, msg = self.donate(donor, target, 10)
            self.assertEqual(msg, "Você não pode doar para si mesmo.")
            self.assertEqual(snapshot(donor, target), before)

    def test_insufficient_balance_no_partial_mutation(self):
        # Alvo com contagem de ontem: nem o reset diário pode acontecer
        # numa doação recusada por saldo.
        donor = make_user(1, 50)
        target = make_user(2, 100, recebimentos_data="2026-12-12", recebimentos_hoje=2)
        before = snapshot(donor, target)
        _, _, msg = self.donate(donor, target, 51)
        self.assertEqual(msg, "Saldo insuficiente para doar.")
        self.assertEqual(snapshot(donor, target), before)

    def test_extreme_amount_above_balance_rejected(self):
        donor, target = make_user(1, 100), make_user(2, 100)
        before = snapshot(donor, target)
        _, _, msg = self.donate(donor, target, 10**30)
        self.assertEqual(msg, "Saldo insuficiente para doar.")
        self.assertEqual(snapshot(donor, target), before)

    def test_corrupt_balances_sanitized_by_models(self):
        # Integração (frente 8): saldo corrompido é saneado p/ 0 na criação
        # do User, então donate nunca vê saldo inválido vindo do storage.
        for saldo in (100.5, True, -5, "abc", None):
            with self.subTest(saldo=repr(saldo)):
                donor, target = make_user(1, saldo), make_user(2, 100)
                self.assertEqual(donor.saldo, 0)
                _, _, msg = self.donate(donor, target, 1)
                self.assertEqual(msg, "Saldo insuficiente para doar.")
                self.assertEqual(target.saldo, 100)


class TestDailyLimit(DonateTestCase):
    def test_limit_is_per_recipient_across_donors(self):
        target = make_user(9, 0)
        donors = [make_user(i, 100) for i in (1, 2, 3)]
        self.assertIn("realizada", self.donate(donors[0], target, 10)[2])
        self.assertIn("realizada", self.donate(donors[1], target, 10)[2])
        before = snapshot(donors[2], target)
        _, _, msg = self.donate(donors[2], target, 10)  # 3ª do dia: bloqueia
        self.assertEqual(
            msg, "Este usuário já atingiu o limite de 2 recebimentos hoje."
        )
        self.assertEqual(snapshot(donors[2], target), before)  # nada se moveu
        self.assertEqual(target.recebimentos_hoje, MAX_DONATIONS_PER_DAY)
        # Outro destinatário continua podendo receber do mesmo doador.
        other = make_user(10, 0)
        self.assertIn("realizada", self.donate(donors[2], other, 10)[2])

    def test_day_rollover_resets_limit(self):
        target = make_user(9, 0)
        donor = make_user(1, 1000)
        late = datetime(2026, 12, 13, 23, 59, 59, tzinfo=UTC)
        self.donate(donor, target, 10, now=late)
        self.donate(donor, target, 10, now=late)
        self.assertIn("limite", self.donate(donor, target, 10, now=late)[2])
        midnight = datetime(2026, 12, 14, 0, 0, 0, tzinfo=UTC)
        _, _, msg = self.donate(donor, target, 10, now=midnight)
        self.assertIn("realizada", msg)
        self.assertEqual(target.recebimentos_data, "2026-12-14")
        self.assertEqual(target.recebimentos_hoje, 1)

    def test_stale_stored_day_resets(self):
        donor = make_user(1, 100)
        target = make_user(2, 0, recebimentos_data="2026-12-01", recebimentos_hoje=2)
        self.assertIn("realizada", self.donate(donor, target, 10)[2])
        self.assertEqual((target.recebimentos_data, target.recebimentos_hoje), (TODAY, 1))

    def test_aware_datetime_converted_to_utc_day(self):
        # 13/12 21:30 em UTC-4 já é 14/12 em UTC: contagem de 13/12 expirou.
        donor = make_user(1, 100)
        target = make_user(2, 0, recebimentos_data=TODAY, recebimentos_hoje=2)
        now = datetime(2026, 12, 13, 21, 30, tzinfo=timezone(timedelta(hours=-4)))
        self.assertIn("realizada", self.donate(donor, target, 10, now=now)[2])
        self.assertEqual(target.recebimentos_data, "2026-12-14")

    def test_aware_datetime_still_previous_utc_day(self):
        # 14/12 01:00 em UTC+14 ainda é 13/12 em UTC: limite continua valendo.
        donor = make_user(1, 100)
        target = make_user(2, 0, recebimentos_data=TODAY, recebimentos_hoje=2)
        now = datetime(2026, 12, 14, 1, 0, tzinfo=timezone(timedelta(hours=14)))
        self.assertIn("limite", self.donate(donor, target, 10, now=now)[2])

    def test_naive_datetime_treated_as_utc_and_date_injection(self):
        donor = make_user(1, 100)
        target = make_user(2, 0, recebimentos_data=TODAY, recebimentos_hoje=2)
        naive_next_day = datetime(2026, 12, 14, 0, 0)  # sem tzinfo = UTC
        self.assertIn("realizada", self.donate(donor, target, 10, now=naive_next_day)[2])
        target2 = make_user(3, 0, recebimentos_data=TODAY, recebimentos_hoje=2)
        self.assertIn(
            "realizada", self.donate(donor, target2, 10, now=date(2026, 12, 14))[2]
        )

    def test_invalid_clock_raises_before_mutation(self):
        for now in ("2026-12-13", 12345, 12.5):
            with self.subTest(now=repr(now)):
                donor, target = make_user(1, 100), make_user(2, 100)
                before = snapshot(donor, target)
                with self.assertRaises(TypeError):
                    self.donate(donor, target, 10, now=now)
                self.assertEqual(snapshot(donor, target), before)

    def test_recebimentos_hoje_helper_injectable(self):
        user = make_user(2, 0, recebimentos_data=TODAY, recebimentos_hoje=2)
        self.assertEqual(self.game._recebimentos_hoje(user, NOW), 2)
        next_day = datetime(2026, 12, 14, tzinfo=UTC)
        self.assertEqual(self.game._recebimentos_hoje(user, next_day), 0)
        self.assertEqual(user.recebimentos_data, "2026-12-14")


class TestCorruptRecipientState(DonateTestCase):
    def test_corrupt_count_fails_closed(self):
        for count in (-5, "1", 1.0, True, None, 99):
            with self.subTest(count=repr(count)):
                donor = make_user(1, 100)
                target = make_user(
                    2, 0, recebimentos_data=TODAY, recebimentos_hoje=count
                )
                _, _, msg = self.donate(donor, target, 10)
                self.assertIn("limite", msg)
                self.assertEqual((donor.saldo, target.saldo), (100, 0))
                self.assertEqual(target.recebimentos_hoje, MAX_DONATIONS_PER_DAY)

    def test_future_stored_date_does_not_reset(self):
        donor = make_user(1, 100)
        blocked = make_user(
            2, 0, recebimentos_data="2026-12-14", recebimentos_hoje=2
        )
        self.assertIn("limite", self.donate(donor, blocked, 10)[2])
        self.assertEqual(blocked.recebimentos_data, "2026-12-14")  # preservada
        allowed = make_user(
            3, 0, recebimentos_data="2026-12-14", recebimentos_hoje=0
        )
        self.assertIn("realizada", self.donate(donor, allowed, 10)[2])
        # Contagem fica registrada no dia futuro: conservador, sem extras.
        self.assertEqual(
            (allowed.recebimentos_data, allowed.recebimentos_hoje),
            ("2026-12-14", 1),
        )

    def test_missing_or_invalid_stored_date_starts_fresh_day(self):
        for stored in (None, "não-é-data", 20261213):
            with self.subTest(stored=repr(stored)):
                donor = make_user(1, 100)
                target = make_user(
                    2, 0, recebimentos_data=stored, recebimentos_hoje=2
                )
                self.assertIn("realizada", self.donate(donor, target, 10)[2])
                self.assertEqual(
                    (target.recebimentos_data, target.recebimentos_hoje), (TODAY, 1)
                )


if __name__ == "__main__":
    unittest.main()
