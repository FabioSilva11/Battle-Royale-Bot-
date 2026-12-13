"""Testes da Frente 9 (config). Somente stdlib, sem rede e sem token real.

Rodar: PYTHONDONTWRITEBYTECODE=1 python3 -m unittest test_front09 -v
"""

import io
import os
import re
import subprocess
import sys
import types as _types
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

CONFIG_VARS = [
    "TELEGRAM_BOT_TOKEN", "MERCADO_PAGO_ACCESS_TOKEN", "USERS_FILE",
    "BASE_ROUBOS", "ROUBOS_RESET_INTERVAL_MINUTES", "MAX_SHIELDS",
    "SHIELD_PRICE", "MAX_RECHARGE_AMOUNT", "ADMIN_IDS",
    "RAFFLE_ENABLED", "RAFFLE_PRIZE", "DAILY_RESET_TIME", "DAILY_RESET_TIMEZONE", "DAILY_RESET_STATE_FILE", "ROULETTE_ENABLED", "ROULETTE_COST",
    "ROULETTE_MAX_SPINS_PER_DAY", "WITHDRAWAL_FEE_PERCENT",
    "ADMIN_STATE_FILE", "RAFFLES_FILE",
]
for _var in CONFIG_VARS:
    os.environ.pop(_var, None)

# Stub de telebot: importar updat/bot_handlers sem a dependência e sem rede.
_fake_telebot = _types.ModuleType("telebot")


class _FakeTeleBot:
    instances = []

    def __init__(self, token):
        self.token = token
        self.polled = False
        _FakeTeleBot.instances.append(self)

    def polling(self):
        self.polled = True

    def infinity_polling(self, **kw):
        self.polled = True

    def get_me(self):
        return types.SimpleNamespace(username="FakeBot")


_fake_telebot.TeleBot = _FakeTeleBot
_fake_telebot.types = _types.ModuleType("telebot.types")
sys.modules.setdefault("telebot", _fake_telebot)

import battle_royale.core.config as config  # noqa: E402
import main as updat  # noqa: E402

TOKEN_LIKE = re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b")


def run_fresh(code, overrides=None):
    """Importa config num processo novo com ambiente controlado."""
    env = {k: v for k, v in os.environ.items() if k not in CONFIG_VARS}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.update(overrides or {})
    return subprocess.run(
        [sys.executable, "-c", code], cwd=HERE, env=env,
        capture_output=True, text=True, timeout=30,
    )


class TestSemToken(unittest.TestCase):
    def test_import_sem_token_e_defaults_seguros(self):
        self.assertEqual(config.TELEGRAM_TOKEN, "")
        self.assertEqual(config.MERCADO_PAGO_ACCESS_TOKEN, "")
        self.assertEqual(config.ADMIN_IDS, frozenset())
        self.assertTrue(config.RAFFLE_ENABLED)
        self.assertTrue(config.ROULETTE_ENABLED)
        self.assertEqual(config.WITHDRAWAL_FEE_PERCENT, 10)
        self.assertEqual(
            (config.BASE_ROUBOS, config.ROUBOS_RESET_INTERVAL_MINUTES,
             config.MAX_SHIELDS, config.SHIELD_PRICE, config.MAX_RECHARGE_AMOUNT),
            (5, 120, 3, 50, 10000),
        )
        self.assertEqual(config.RAFFLE_PRIZE, 50)
        self.assertEqual(
            (config.ROULETTE_COST, config.ROULETTE_MAX_SPINS_PER_DAY),
            (20, 3),
        )

    def test_require_token_erro_claro(self):
        for bad in (None, "", "   "):
            with self.assertRaises(config.ConfigError) as ctx:
                config.require_telegram_token(bad)
            self.assertIn("TELEGRAM_BOT_TOKEN", str(ctx.exception))
        self.assertEqual(config.require_telegram_token("  fake  "), "fake")

    def test_processo_novo_sem_token_importa_mas_nao_arranca(self):
        result = run_fresh(
            "import battle_royale.core.config as config; print(repr(config.TELEGRAM_TOKEN)); "
            "config.require_telegram_token()"
        )
        self.assertIn("''", result.stdout)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("TELEGRAM_BOT_TOKEN não definido", result.stderr)


class TestValidacaoInteiros(unittest.TestCase):
    def test_helper_limites_e_formato(self):
        with mock.patch.dict(os.environ, {"X_TEST": " 7 "}):
            self.assertEqual(config._env_int("X_TEST", 1, 0, 10), 7)
        for raw in ("abc", "1.5", "1_000", "1e3"):
            with mock.patch.dict(os.environ, {"X_TEST": raw}):
                with self.assertRaises(config.ConfigError) as ctx:
                    config._env_int("X_TEST", 1, 0, 10)
                self.assertIn("X_TEST", str(ctx.exception))
                self.assertIn("entre 0 e 10", str(ctx.exception))
        for raw in ("-1", "11"):
            with mock.patch.dict(os.environ, {"X_TEST": raw}):
                with self.assertRaisesRegex(config.ConfigError, "fora dos limites"):
                    config._env_int("X_TEST", 1, 0, 10)
        with mock.patch.dict(os.environ, {"X_TEST": "  "}):
            self.assertEqual(config._env_int("X_TEST", 3, 0, 10), 3)

    def test_env_invalida_falha_na_importacao_com_nome(self):
        cases = [
            ({"BASE_ROUBOS": "cinco"}, "BASE_ROUBOS"),
            ({"BASE_ROUBOS": "0"}, "BASE_ROUBOS"),
            ({"SHIELD_PRICE": "-5"}, "SHIELD_PRICE"),
            ({"WITHDRAWAL_FEE_PERCENT": "51"}, "WITHDRAWAL_FEE_PERCENT"),
            ({"RAFFLE_ENABLED": "talvez"}, "RAFFLE_ENABLED"),
            ({"ADMIN_IDS": "123,abc"}, "ADMIN_IDS"),
            ({"ADMIN_IDS": "-42"}, "ADMIN_IDS"),
            ({"RAFFLE_PRIZE": "101"}, "RAFFLE_PRIZE"),
            ({"ROULETTE_MAX_SPINS_PER_DAY": "4"}, "ROULETTE_MAX_SPINS_PER_DAY"),
        ]
        for overrides, name in cases:
            with self.subTest(overrides=overrides):
                result = run_fresh("import battle_royale.core.config", overrides)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(name, result.stderr)

    def test_env_valida_sobrepoe_defaults(self):
        result = run_fresh(
            "import battle_royale.core.config as config; print(config.BASE_ROUBOS, sorted(config.ADMIN_IDS), "
            "config.RAFFLE_ENABLED, config.ROULETTE_COST, "
            "config.WITHDRAWAL_FEE_PERCENT, bool(config.TELEGRAM_TOKEN))",
            {"TELEGRAM_BOT_TOKEN": "fake-test-token", "BASE_ROUBOS": "9",
             "ADMIN_IDS": "111, 222;111", "RAFFLE_ENABLED": "sim",
             "ROULETTE_COST": "250", "WITHDRAWAL_FEE_PERCENT": "5"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("9 [111, 222] True 250 5 True", result.stdout)


class TestAdminIds(unittest.TestCase):
    def test_parse_dedupe_e_is_admin(self):
        with mock.patch.dict(os.environ, {"ADMIN_IDS": "111,222 111;333"}):
            self.assertEqual(config._env_admin_ids(), frozenset({111, 222, 333}))
        with mock.patch.object(config, "ADMIN_IDS", frozenset({111})):
            self.assertTrue(config.is_admin(111))
            self.assertFalse(config.is_admin(222))
            self.assertFalse(config.is_admin("111"))
            self.assertFalse(config.is_admin(True))
            self.assertFalse(config.is_admin(None))


class TestArranqueUpdat(unittest.TestCase):
    def setUp(self):
        _FakeTeleBot.instances.clear()

    def test_create_bot_sem_token_nao_constroi_cliente(self):
        with self.assertRaisesRegex(config.ConfigError, "TELEGRAM_BOT_TOKEN"):
            updat.create_bot()
        self.assertEqual(_FakeTeleBot.instances, [])

    def test_create_bot_com_token_fake(self):
        bot = updat.create_bot("  fake-test-token  ")
        self.assertEqual(bot.token, "fake-test-token")

    def test_main_sem_token_retorna_2_com_erro_claro(self):
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            code = updat.main()
        self.assertEqual(code, 2)
        self.assertIn("TELEGRAM_BOT_TOKEN", stderr.getvalue())
        self.assertEqual(_FakeTeleBot.instances, [])

    def test_main_com_bot_fake_registra_e_polla(self):
        bot = _FakeTeleBot("fake-test-token")
        handlers = mock.Mock()
        with mock.patch.object(updat, "create_bot", return_value=bot), \
                mock.patch.object(updat, "UserStorage"), \
                mock.patch.object(updat, "GameService"), \
                mock.patch.object(updat, "BotHandlers", return_value=handlers):
            self.assertEqual(updat.main(), 0)
        handlers.register.assert_called_once_with()
        self.assertTrue(bot.polled)


class TestSemSegredosNosArquivos(unittest.TestCase):
    def test_config_sem_token_hardcoded(self):
        source = (HERE / "battle_royale" / "core" / "config.py").read_text(encoding="utf-8")
        self.assertIsNone(TOKEN_LIKE.search(source))
        self.assertIn('_raw("TELEGRAM_BOT_TOKEN") or ""', source)
        self.assertIn('_raw("MERCADO_PAGO_ACCESS_TOKEN") or ""', source)

    def test_env_example_completo_e_sem_segredos(self):
        text = (HERE / ".env.example").read_text(encoding="utf-8")
        self.assertIsNone(TOKEN_LIKE.search(text))
        for var in CONFIG_VARS:
            self.assertRegex(text, rf"(?m)^{var}=")
        self.assertRegex(text, r"(?m)^TELEGRAM_BOT_TOKEN=\s*$")
        self.assertRegex(text, r"(?m)^MERCADO_PAGO_ACCESS_TOKEN=\s*$")
        self.assertRegex(text, r"(?m)^ADMIN_IDS=\s*$")


if __name__ == "__main__":
    unittest.main()
