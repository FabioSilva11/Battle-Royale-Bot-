"""Regressao frente 15 — pagamentos legados desativados e idempotentes.

Sem rede: o unico "transporte" e um fake local; urlopen e sabotado para
explodir se qualquer caminho tentar rede. Rodar:
    PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_front15 -v
"""

import inspect
import threading
import unittest
import urllib.request

import battle_royale.services.payment_service as payments
from battle_royale.domain.user import User
from battle_royale.services.payment_service import DISABLED_MESSAGE, PaymentService, sanitize_payment_id


def make_user(user_id, saldo=100):
    return User(None, user_id, "Nome", None, f"user{user_id}", saldo=saldo)


class FakeTransport:
    """Mock local da API: registra chamadas, nunca toca a rede."""

    def __init__(self):
        self.calls = []
        self.store = {}  # payment_id -> {"status":..., "transaction_amount":...}
        self.next_id = 1000

    def __call__(self, method, path, payload):
        self.calls.append((method, path, payload))
        if method == "POST":
            self.next_id += 1
            pid = str(self.next_id)
            self.store[pid] = {
                "status": "approved",
                "transaction_amount": payload["transaction_amount"],
            }
            return {"id": pid}
        pid = path.rsplit("/", 1)[-1]
        return dict(self.store.get(pid, {"status": "not_found"}))


class NoNetworkTestCase(unittest.TestCase):
    def setUp(self):
        self._real_urlopen = urllib.request.urlopen

        def explode(*a, **k):
            raise AssertionError("rede proibida nos testes da frente 15")

        urllib.request.urlopen = explode

    def tearDown(self):
        urllib.request.urlopen = self._real_urlopen


class TestDesativadoSemMock(NoNetworkTestCase):
    def test_criar_e_verificar_respondem_desativado_sem_creditar(self):
        svc = PaymentService()  # sem mock: inerte
        dono = make_user(111)
        pid, info, img = svc.create_pix_payment(500, dono)
        self.assertEqual(pid, "")
        self.assertEqual(info, DISABLED_MESSAGE)
        self.assertIsNone(img)
        self.assertEqual(svc.check_payment_status("1001"), ("disabled", False, 0))
        credited, amount, msg = svc.credit_payment("1001", dono)
        self.assertFalse(credited)
        self.assertEqual(amount, 0)
        self.assertEqual(msg, DISABLED_MESSAGE)
        self.assertEqual(dono.saldo, 100)
        self.assertFalse(svc.enabled)
        self.assertFalse(payments.REAL_PAYMENTS_ENABLED)
        self.assertIn("desativada", DISABLED_MESSAGE)
        self.assertIn("jogando", DISABLED_MESSAGE)

    def test_modulo_sem_rede_e_sem_token(self):
        src = inspect.getsource(payments)
        self.assertNotIn("urllib.request", src)
        self.assertNotIn("MERCADO_PAGO", src)
        self.assertNotIn("from config import", src)


class TestMockIdempotenteEDono(NoNetworkTestCase):
    def setUp(self):
        super().setUp()
        self.transport = FakeTransport()
        self.svc = PaymentService(transport=self.transport)
        self.dono = make_user(111)
        self.terceiro = make_user(999)
        self.pid, _, _ = self.svc.create_pix_payment(500, self.dono)
        self.assertTrue(self.pid)

    def test_exploit_credito_duplicado_morto(self):
        ok, amount, _ = self.svc.credit_payment(self.pid, self.dono)
        self.assertTrue(ok)
        self.assertEqual(amount, 500)
        self.assertEqual(self.dono.saldo, 600)
        for _ in range(3):  # verificar de novo nunca credita de novo
            ok, amount, _ = self.svc.credit_payment(self.pid, self.dono)
            self.assertFalse(ok)
            self.assertEqual(amount, 0)
        self.assertEqual(self.dono.saldo, 600)

    def test_exploit_terceiro_nao_credita_e_nao_consome(self):
        ok, _, _ = self.svc.credit_payment(self.pid, self.terceiro)
        self.assertFalse(ok)
        self.assertEqual(self.terceiro.saldo, 100)
        self.assertEqual(self.dono.saldo, 100)
        # tentativa do terceiro nao queima o credito do dono
        ok, _, _ = self.svc.credit_payment(self.pid, self.dono)
        self.assertTrue(ok)
        self.assertEqual(self.dono.saldo, 600)
        # nem depois de creditado o terceiro ganha algo
        ok, _, _ = self.svc.credit_payment(self.pid, self.terceiro)
        self.assertFalse(ok)
        self.assertEqual(self.terceiro.saldo, 100)

    def test_pagamento_desconhecido_nunca_credita(self):
        # mesmo que o mock dissesse "approved", sem registro/vinculo nao credita
        self.transport.store["7777"] = {"status": "approved", "transaction_amount": 500}
        for quem in (self.dono, self.terceiro):
            ok, _, _ = self.svc.credit_payment("7777", quem)
            self.assertFalse(ok)
        self.assertEqual((self.dono.saldo, self.terceiro.saldo), (100, 100))

    def test_check_nunca_autoriza_credito_legado(self):
        # simula o handler antigo: so creditaria se o 2o retorno fosse True
        for _ in range(3):
            status, autoriza, amount = self.svc.check_payment_status(self.pid)
            self.assertEqual(status, "approved")
            self.assertFalse(autoriza)
            if status == "approved" and autoriza:
                self.dono.saldo += amount
        self.assertEqual(self.dono.saldo, 100)

    def test_nao_aprovado_nao_credita_depois_aprovado_credita_uma_vez(self):
        self.transport.store[self.pid]["status"] = "pending"
        ok, _, _ = self.svc.credit_payment(self.pid, self.dono)
        self.assertFalse(ok)
        self.assertEqual(self.dono.saldo, 100)
        self.transport.store[self.pid]["status"] = "approved"
        ok, _, _ = self.svc.credit_payment(self.pid, self.dono)
        self.assertTrue(ok)
        self.assertEqual(self.dono.saldo, 600)

    def test_valor_adulterado_na_resposta_nao_infla_nem_credita(self):
        self.transport.store[self.pid]["transaction_amount"] = 999999
        ok, _, _ = self.svc.credit_payment(self.pid, self.dono)
        self.assertFalse(ok)
        self.assertEqual(self.dono.saldo, 100)
        self.transport.store[self.pid]["transaction_amount"] = 500
        ok, amount, _ = self.svc.credit_payment(self.pid, self.dono)
        self.assertTrue(ok)
        self.assertEqual(amount, 500)  # valor registrado, nao o da resposta
        self.assertEqual(self.dono.saldo, 600)

    def test_recriar_mesmo_id_nao_reseta_credito_nem_troca_dono(self):
        self.svc.credit_payment(self.pid, self.dono)
        self.assertEqual(self.dono.saldo, 600)
        # mock passa a devolver o mesmo id: nao pode reabrir o credito
        self.transport.next_id = int(self.pid) - 1
        pid2, _, _ = self.svc.create_pix_payment(500, self.dono)
        self.assertEqual(pid2, self.pid)
        ok, _, _ = self.svc.credit_payment(self.pid, self.dono)
        self.assertFalse(ok)
        self.assertEqual(self.dono.saldo, 600)
        # nem registrar o id do dono em nome de terceiro
        self.transport.next_id = int(self.pid) - 1
        pid3, info, _ = self.svc.create_pix_payment(500, self.terceiro)
        self.assertEqual(pid3, "")
        self.assertIn("outro usuario", info)

    def test_concorrencia_credita_exatamente_uma_vez(self):
        resultados = []
        threads = [
            threading.Thread(
                target=lambda: resultados.append(
                    self.svc.credit_payment(self.pid, self.dono)[0]
                )
            )
            for _ in range(16)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(resultados.count(True), 1)
        self.assertEqual(self.dono.saldo, 600)

    def test_valores_invalidos_nao_criam_pagamento(self):
        for valor in (0, -5, True, 10.5, "500", None):
            pid, _, _ = self.svc.create_pix_payment(valor, self.dono)
            self.assertEqual(pid, "", repr(valor))


class TestSanitizacaoPaymentId(NoNetworkTestCase):
    MALICIOSOS = [
        "../../v1/payments/1",
        "123?x=../admin",
        "123#frag",
        "123/456",
        "..",
        "",
        "   ",
        "a b",
        "x" * 65,
        None,
        123,
        "123\n456",
        "%2e%2e%2fadmin",
    ]

    def test_sanitize_allowlist(self):
        self.assertEqual(sanitize_payment_id("12345"), "12345")
        self.assertEqual(sanitize_payment_id("abc-DEF_123"), "abc-DEF_123")
        for mau in self.MALICIOSOS:
            self.assertIsNone(sanitize_payment_id(mau), repr(mau))

    def test_id_malicioso_nunca_chega_ao_transport_nem_credita(self):
        transport = FakeTransport()
        svc = PaymentService(transport=transport)
        dono = make_user(111)
        pid, _, _ = svc.create_pix_payment(500, dono)
        chamadas_antes = len(transport.calls)
        for mau in self.MALICIOSOS:
            self.assertEqual(svc.check_payment_status(mau)[0], "invalid")
            ok, _, _ = svc.credit_payment(mau, dono)
            self.assertFalse(ok)
        self.assertEqual(len(transport.calls), chamadas_antes)
        self.assertEqual(dono.saldo, 100)
        # e o caminho legitimo usa o id citado, sem caracteres crus
        svc.credit_payment(pid, dono)
        paths = [p for _, p, _ in transport.calls]
        self.assertTrue(all(".." not in p and "?" not in p for p in paths))


if __name__ == "__main__":
    unittest.main()
