import math
import random
from typing import Callable, Optional, Tuple, Union
from datetime import date
from datetime import datetime, time, timedelta, timezone
from datetime import datetime as _RealDateTime  # isinstance estável p/ relógios falsos

from battle_royale.domain.user import User
from battle_royale.core.config import MAX_SHIELDS, BASE_ROUBOS, ROUBOS_RESET_INTERVAL_MINUTES


def _today_str(now: Optional[datetime] = None) -> str:
    # Usa UTC para simplificar o controle por dia
    return (now or datetime.now(timezone.utc)).date().isoformat()


def _format_interval(minutes: int) -> str:
    """90 -> '1h30min', 120 -> '2h', 45 -> '45min'."""
    hours, mins = divmod(int(minutes), 60)
    if hours and mins:
        return f"{hours}h{mins:02d}min"
    if hours:
        return f"{hours}h"
    return f"{mins}min"


MAX_DONATIONS_PER_DAY = 2
MAX_DONATION_VALUE_PER_DAY = 100  # anti alt-farm (frente 17)
ROBBERY_TRANSFER_MIN_FRACTION = 0.15  # roubo/perda: 15% a 100% do saldo de quem perde
ROBBERY_TRANSFER_MAX_FRACTION = 1.0
DAILY_RESCUE_AMOUNT = 10  # resgate diário se saldo == 0 (frente 17)


def _resolve_today(now: Optional[Union[datetime, date]] = None) -> date:
    """Resolve o dia (UTC) de um relógio/data injetável.

    - ``None``: relógio real, em UTC.
    - ``datetime`` com tzinfo: convertido para UTC antes de pegar o dia.
    - ``datetime`` sem tzinfo: interpretado como já estando em UTC.
    - ``date``: usado como está (já é o dia UTC desejado).
    Qualquer outro tipo é erro de programação e levanta ``TypeError``
    antes de qualquer mutação.
    """
    if now is None:
        return datetime.now(timezone.utc).date()
    if isinstance(now, _RealDateTime):
        if now.tzinfo is None:
            return now.date()
        return now.astimezone(timezone.utc).date()
    if isinstance(now, date):
        return now
    raise TypeError("now deve ser datetime, date ou None")


def _today_str(now: Optional[Union[datetime, date]] = None) -> str:
    # Usa UTC para simplificar o controle por dia
    return _resolve_today(now).isoformat()



ROBBERY_SUCCESS_PROBABILITY = 0.5
SHIELD_BREAK_PROBABILITY = 0.20  # quebra escudo e rouba na mesma ação
# Valor transferido: inteiro uniforme entre 15% e 100% do saldo de quem
# perde (alvo no sucesso, atacante na falha/bloqueio). Quem perde pode
# zerar — é a regra pedida pelo Fabio (chance de zerar >= 40% quando
# vários atacam a mesma pessoa) — mas nunca fica negativo: o teto é o
# próprio saldo. Saldo <= 0 não é uma tentativa válida.


def robbery_transfer_range(balance: int) -> Tuple[int, int]:
    """Faixa (mínimo, máximo) transferível a partir de ``balance``.

    (0, 0) se ``balance <= 0``; senão (ceil(15% do saldo), saldo),
    com mínimo de 1 moeda.
    """
    if balance <= 0:
        return (0, 0)
    low = max(1, math.ceil(balance * ROBBERY_TRANSFER_MIN_FRACTION))
    return (min(low, balance), balance)


def robbery_transfer_cap(balance: int) -> int:
    """Máximo transferível num roubo a partir de ``balance`` (= o saldo)."""
    return robbery_transfer_range(balance)[1]


def _robbery_amount(rng, balance: int) -> int:
    """Sorteia a transferência na faixa de 15% a 100% de ``balance``.

    Clamp defensivo: mesmo um RNG fora do contrato não quebra os
    limites nem deixa saldo negativo.
    """
    low, high = robbery_transfer_range(balance)
    if high <= 0:
        return 0
    return max(low, min(high, rng.randint(low, high)))



class GameService:
    """Relógio e config injetáveis (testes/integração); defaults = config.py.

    ``clock``: callable sem argumentos retornando ``datetime`` (aware de
    preferência; naive é interpretado como UTC). Cada método público aceita
    ``now=`` para sobrescrever o clock numa chamada específica.
    Overrides de config ``None`` leem os valores de config.py a cada uso.
    """

    def __init__(
        self,
        clock: Optional[Callable[[], datetime]] = None,
        base_roubos: Optional[int] = None,
        reset_interval_minutes: Optional[int] = None,
        max_shields: Optional[int] = None,
        rng=None,
        robbery_success_probability: float = ROBBERY_SUCCESS_PROBABILITY,
        shield_break_probability: float = SHIELD_BREAK_PROBABILITY,
    ) -> None:
        if base_roubos is not None and int(base_roubos) < 0:
            raise ValueError("base_roubos não pode ser negativo")
        if reset_interval_minutes is not None and int(reset_interval_minutes) <= 0:
            raise ValueError("reset_interval_minutes deve ser positivo")
        if max_shields is not None and int(max_shields) < 0:
            raise ValueError("max_shields não pode ser negativo")
        self._clock = clock
        self._base_roubos_override = base_roubos
        self._reset_interval_override = reset_interval_minutes
        self._max_shields_override = max_shields
        self.rng = rng if rng is not None else random.Random()
        self.set_robbery_success_probability(robbery_success_probability)
        self.set_shield_break_probability(shield_break_probability)

    def set_robbery_success_probability(self, probability: float) -> None:
        """Chance de sucesso do roubo sem escudo: nunca 0% nem 100%.

        O roubo NUNCA é garantido: sempre há chance de falhar e perder
        moedas para o alvo. Limites sãos: 10% a 90%.
        """
        value = float(probability)
        if not 0.10 <= value <= 0.90:
            raise ValueError("probabilidade de sucesso do roubo deve ficar entre 10% e 90%")
        self.robbery_success_probability = value

    def set_shield_break_probability(self, probability: float) -> None:
        """Chance de quebrar o escudo e roubar na mesma ação (5% a 80%).

        Escudo não é bloqueio absoluto, mas também nunca é inútil:
        nunca 0% nem 100%.
        """
        value = float(probability)
        if not 0.05 <= value <= 0.80:
            raise ValueError("probabilidade de quebrar escudo deve ficar entre 5% e 80%")
        self.shield_break_probability = value

    # -- config efetiva (override ou config.py, validada a cada uso) --
    @property
    def base_roubos(self) -> int:
        value = BASE_ROUBOS if self._base_roubos_override is None else self._base_roubos_override
        if int(value) < 0:
            raise ValueError("BASE_ROUBOS não pode ser negativo")
        return int(value)

    @base_roubos.setter
    def base_roubos(self, value: int) -> None:
        if int(value) < 1:
            raise ValueError("ataques por dia deve ser >= 1")
        self._base_roubos_override = int(value)

    @property
    def reset_interval_minutes(self) -> int:
        value = (
            ROUBOS_RESET_INTERVAL_MINUTES
            if self._reset_interval_override is None
            else self._reset_interval_override
        )
        if int(value) <= 0:  # intervalo <= 0 resetaria em toda chamada (exploit)
            raise ValueError("ROUBOS_RESET_INTERVAL_MINUTES deve ser positivo")
        return int(value)

    @property
    def max_shields(self) -> int:
        value = MAX_SHIELDS if self._max_shields_override is None else self._max_shields_override
        if int(value) < 0:
            raise ValueError("MAX_SHIELDS não pode ser negativo")
        return int(value)

    # -- relógio --
    def _resolve_now(self, now: Optional[datetime] = None) -> datetime:
        """Agora timezone-aware em UTC. Naive (legado/clock simples) = UTC."""
        if now is None:
            now = self._clock() if self._clock is not None else datetime.now(timezone.utc)
        if not isinstance(now, _RealDateTime):
            raise TypeError("now/clock deve retornar datetime")
        if now.tzinfo is None:
            return now.replace(tzinfo=timezone.utc)
        return now.astimezone(timezone.utc)

    @staticmethod
    def _parse_last_reset(value) -> Optional[datetime]:
        """Timestamp salvo -> datetime aware UTC, ou None se ausente/inválido.

        Aceita ISO com offset, sufixo 'Z' e naive legado (utcnow().isoformat(),
        interpretado como UTC). Nunca levanta: inválido não pode virar refill.
        """
        if isinstance(value, _RealDateTime):
            parsed = value
        elif isinstance(value, str) and value.strip():
            text = value.strip()
            if text.endswith(("Z", "z")):
                text = text[:-1] + "+00:00"
            try:
                parsed = datetime.fromisoformat(text)
            except ValueError:
                return None
        else:
            return None
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    @property
    def welcome_message(self) -> str:
        return (
            "Bem-vindo ao Battle Royale Bot!\n"
            "- 💰 Você começa com 100 moedas\n"
            f"- 🔒 {self.base_roubos} chances para roubar outros usuários\n"
            f"- 🛡️ 1 escudo de proteção (máximo {self.max_shields})\n"
"- ♻️ Ataques: 5 por dia para todo mundo, resetando à meia-noite "
            "(00:00 America/Boa_Vista), sem acumular\n"
            "Use /regras para saber como jogar."
        )

    @property
    def regras_message(self) -> str:
        return (
            "Regras do jogo:\n"
            "1. Use /status para ver seu saldo, escudo e chances de roubo.\n"
            f"2. Use /roubar @usuario para tentar roubar. O roubo NUNCA é garantido: "
            f"sem escudo, {round(self.robbery_success_probability * 100)}% de sucesso e "
            f"{100 - round(self.robbery_success_probability * 100)}% de falha — na falha, "
            "você perde de 15% a 100% do seu saldo para o alvo — dá para zerar. "
            "Quem rouba também tira de 15% a 100% do saldo do alvo. "
            f"Com escudo: {round(self.shield_break_probability * 100)}% de chance de QUEBRAR o escudo "
            f"e roubar na mesma ação; {100 - round(self.shield_break_probability * 100)}% de ser "
            "bloqueado (consome 1 escudo e você perde moedas para o alvo).\n"
            "3. Use /doar <valor> @usuario para doar. Limites: alvo recebe no máximo 2 doações e 100 moedas por dia.\n"
            f"4. Escudos protegem contra roubo, consumindo 1 por tentativa, até {self.max_shields} (máximo).\n"
f"5. Ataques: {self.base_roubos} por dia para todo mundo, resetando à meia-noite "
            "(00:00 America/Boa_Vista), sem acumular. Reset de ataques comprável na loja (teto 2/dia).\n"
            "6. Compras e financeiro são no PRIVADO do bot: /loja, /comprar <item>, /inventario, /historico, /roleta, /sacar. Batalha é no GRUPO: /roubar, /vinganca, /doar, /top10. /regras, /status, /sorteio, /emprestar e /emprestimos funcionam nos dois.\n"
            "7. /sorteio entra grátis no sorteio diário; /roleta (privado) gira até 3x/dia por 20 moedas (tabela em /roleta tabela).\n"
            "8. /sacar <valor> (privado) guarda moedas no cofre com taxa de 10% em moedas virtuais para o tesouro. Sem dinheiro real.\n"
            "9. A mesma pessoa só pode ser roubada 1x por dia por você. Quem foi atacado ganha 1 contra-ataque: /vinganca @usuario contra quem te atacou hoje (vale até a meia-noite, não gasta seus 5 ataques e pode ser tentado mesmo com saldo zerado).\n"
            "10. Sua identidade é seu user_id do Telegram: trocar nome/@ não perde saldo nem foge de dívida/vingança. Alvo pode ser @atual, menção tocável ou reply à mensagem da pessoa.\n"
            "11. Empréstimo: /emprestar <valor> @usuario [juros%] (padrão 10%, teto do admin até 30%, juros simples). Devedor aceita/recusa no privado, vence em 7 dias e o DÉBITO É AUTOMÁTICO assim que o saldo alcançar o restante. Um empréstimo ativo por devedor; vencido não compra nem retira do cofre até quitar.\n"
        )

    def next_roubo_reset_at(
        self, user: User, now: Optional[datetime] = None
    ) -> datetime:
        """Próxima meia-noite America/Boa_Vista (aware UTC), sem mutar."""
        now = self._resolve_now(now)
        bv = timezone(timedelta(hours=-4))
        local = now.astimezone(bv)
        candidate = datetime.combine(local.date(), time.min, tzinfo=bv)
        if local >= candidate:
            candidate += timedelta(days=1)
        return candidate.astimezone(timezone.utc)

    def format_status(
        self,
        user: User,
        now: Optional[datetime] = None,
        persist: Optional[Callable[[User], None]] = None,
    ) -> str:
        """Texto do /status refletindo a config e o próximo reset.

        Pode mutar ``user`` (reset de chances, rollover de recebimentos).
        Passe ``persist`` (ex.: ``storage.upsert``) para garantir a gravação:
        ele é chamado exatamente uma vez, só se algo mutou. Sem ``persist``,
        quem chama é responsável por persistir o usuário.
        """
        now = self._resolve_now(now)
        before = (
            user.roubos,
            user.last_roubo_reset,
            user.recebimentos_data,
            user.recebimentos_hoje,
        )
        self.reset_roubos_if_needed(user, now=now)
        recebimentos = self._recebimentos_hoje(user, now=now)
        after = (
            user.roubos,
            user.last_roubo_reset,
            user.recebimentos_data,
            user.recebimentos_hoje,
        )
        if persist is not None and after != before:
            persist(user)
        next_reset = self.next_roubo_reset_at(user, now=now)
        # Teto em minutos: nunca anunciar "em 0min" antes de o reset valer.
        remaining_minutes = max(
            1, math.ceil((next_reset - now).total_seconds() / 60)
        )
        return (
            f"Status de {user.user_name or user.nome or user.user_id}:\n"
            f"- 💰 Saldo: {user.saldo}\n"
            f"- 🛡️ Escudo (máximo {self.max_shields}): "
            f"{max(0, user.escudo)}/{self.max_shields}\n"
            f"- 🔒 Chances de roubo: {max(0, user.roubos)}/{self.base_roubos}\n"
f"- ♻️ Ataques resetam à meia-noite (00:00 America/Boa_Vista), "
            f"em {_format_interval(remaining_minutes)}\n"
            f"- 🎁 Recebimentos hoje: {recebimentos} / 2\n"
        )

    def reset_roubos_if_needed(
        self, user: User, now: Optional[datetime] = None
    ) -> bool:
        """Sem refill intra-dia: ataques são 5/dia, reset só à meia-noite
        (DailyResetService). Aqui só repara a âncora ausente/inválida/futura
        e limita chances legadas ao teto diário. Retorna True se mutou."""
        now = self._resolve_now(now)
        mutated = False
        if user.roubos > self.base_roubos:
            user.roubos = self.base_roubos
            mutated = True
        last = self._parse_last_reset(user.last_roubo_reset)
        if last is None or last > now:
            user.last_roubo_reset = now.isoformat()
            mutated = True
        return mutated


    def _reset_recebimentos_if_needed(
        self, user: User, now: Optional[Union[datetime, date]] = None
    ) -> None:
        """Zera a contagem se o dia (UTC) virou; garante 0 <= contagem <= 2.

        Data armazenada ausente, inválida ou passada: novo dia, contagem 0.
        Data de hoje ou futura (relógio andou para trás / dado adulterado):
        NÃO zera — zerar daria recebimentos extras. Contagem corrompida
        (não-int, bool ou negativa) é tratada como limite atingido
        (fail-closed) e contagem acima do limite é truncada no limite,
        para nunca permitir mais de MAX_DONATIONS_PER_DAY recebimentos.
        """
        today = _resolve_today(now)
        stored_date = None
        if isinstance(user.recebimentos_data, str):
            try:
                stored_date = date.fromisoformat(user.recebimentos_data)
            except ValueError:
                stored_date = None
        if stored_date is None or stored_date < today:
            user.recebimentos_data = today.isoformat()
            user.recebimentos_hoje = 0
            user.recebimentos_valor_hoje = 0
            return
        count = user.recebimentos_hoje
        if type(count) is not int or count < 0 or count > MAX_DONATIONS_PER_DAY:
            user.recebimentos_hoje = MAX_DONATIONS_PER_DAY
        valor = getattr(user, "recebimentos_valor_hoje", 0)
        if type(valor) is not int or valor < 0 or valor > MAX_DONATION_VALUE_PER_DAY:
            user.recebimentos_valor_hoje = MAX_DONATION_VALUE_PER_DAY

    def _recebimentos_hoje(
        self, user: User, now: Optional[Union[datetime, date]] = None
    ) -> int:
        self._reset_recebimentos_if_needed(user, now)
        return user.recebimentos_hoje

    def donate(
        self,
        donor: User,
        target: User,
        amount: int,
        now: Optional[Union[datetime, date]] = None,
    ) -> Tuple[User, User, str]:
        """Transfere ``amount`` moedas de ``donor`` para ``target``.

        Contrato (o parsing do texto é do handler, frente 16):
        - ``amount`` tem de ser ``int`` exato e positivo. ``bool``,
          ``float`` (mesmo integral, ex. 10.0), ``str``, ``None`` etc. são
          recusados com mensagem, sem exceção e sem mutar nada. Ou seja,
          o handler deve entregar um int já parseado; o que o texto
          original aceita (``+10``, ``1_0``...) é decisão do parsing dele.
        - Auto-doação (mesmo ``user_id``) e saldo insuficiente também são
          recusados sem nenhuma mutação parcial.
        - Limite de MAX_DONATIONS_PER_DAY (2) recebimentos por
          DESTINATÁRIO por dia UTC, somando todos os doadores; não há
          limite para quem doa. Na recusa por limite nenhuma moeda se
          move e a contagem não incrementa (só pode ter ocorrido o reset
          diário/normalização do destinatário, que o chamador deve
          persistir — o handler atual já faz upsert dos dois sempre).
        - Sucesso conserva moedas: donor -= amount, target += amount e a
          contagem do destinatário sobe exatamente 1.
        - ``now`` injeta relógio/data p/ testes (ver ``_resolve_today``);
          omitido, usa o relógio real em UTC, como antes.
        Sempre retorna ``(donor, target, mensagem)``.
        """
        # Valida o relógio injetado antes de qualquer mutação.
        today = _resolve_today(now)

        # validações básicas (nenhuma muta estado)
        if donor.user_id == target.user_id:
            return donor, target, "Você não pode doar para si mesmo."
        if type(amount) is not int:  # rejeita bool (subclasse de int) e float/str/...
            return donor, target, "Informe um valor inteiro positivo para doar."
        if amount <= 0:
            return donor, target, "Informe um valor positivo para doar."
        if (
            type(donor.saldo) is not int
            or type(target.saldo) is not int
            or donor.saldo < 0
            or target.saldo < 0
        ):
            return donor, target, "Saldo inválido para doar."
        if donor.saldo < amount:
            return donor, target, "Saldo insuficiente para doar."

        # limite de recebimentos por dia (por destinatário)
        self._reset_recebimentos_if_needed(target, today)
        if target.recebimentos_hoje >= MAX_DONATIONS_PER_DAY:
            return (
                donor,
                target,
                f"Este usuário já atingiu o limite de {MAX_DONATIONS_PER_DAY} "
                "recebimentos hoje.",
            )

        if target.recebimentos_valor_hoje + amount > MAX_DONATION_VALUE_PER_DAY:
            return (
                donor,
                target,
                f"Este usuário já atingiu o limite de {MAX_DONATION_VALUE_PER_DAY} "
                "moedas recebidas por doação hoje.",
            )

        # efetiva transferência (conserva o total de moedas)
        donor.saldo -= amount
        target.saldo += amount
        target.recebimentos_hoje += 1
        target.recebimentos_valor_hoje += amount
        msg = (
            f"Doação realizada: {donor.user_name or donor.user_id} enviou {amount} moedas "
            f"para {target.user_name or target.user_id}."
        )
        return donor, target, msg


    def claim_daily_rescue(self, user: User, now=None) -> int:
        """+10 moedas 1x/dia se saldo == 0 (fonte limitada, frente 17).

        Evita jogador travado sem poder roubar/comprar. Retorna o valor
        creditado (0 se não elegível). Quem chama persiste o usuário.
        """
        today = _resolve_today(now if now is not None else self._resolve_now()).isoformat()
        if user.saldo == 0 and getattr(user, "resgate_data", None) != today:
            user.saldo += DAILY_RESCUE_AMOUNT
            user.resgate_data = today
            return DAILY_RESCUE_AMOUNT
        return 0

    def _today_bv(self) -> str:
        """Data de hoje em America/Boa_Vista (dia do jogo, reset 00:00)."""
        now = self._resolve_now(None)
        return now.astimezone(timezone(timedelta(hours=-4))).date().isoformat()

    @staticmethod
    def _daily_ids(user: User, data_attr: str, list_attr: str, today: str):
        """Lista diária do usuário; virou o dia, a lista de ontem não vale."""
        if getattr(user, data_attr, None) != today:
            return []
        return list(getattr(user, list_attr, []) or [])

    def _register_attack(self, attacker: User, target: User, today: str,
                         revenge: bool) -> None:
        """Registra o ataque do dia e concede a vingança da vítima.

        Ataque normal: atacante fica proibido de roubar o mesmo alvo de
        novo hoje, e a vítima ganha 1 contra-ataque (vingança) contra
        ele, válido até a meia-noite — tenha o ataque dado certo ou não.
        Vingança: consome o contra-ataque, não gera nova vingança (sem
        pingue-pongue infinito) e também conta como ataque ao alvo hoje.
        """
        alvos = self._daily_ids(attacker, "ataques_data",
                                "ataques_alvos_hoje", today)
        if target.user_id not in alvos:
            alvos.append(target.user_id)
        attacker.ataques_data = today
        attacker.ataques_alvos_hoje = alvos
        if revenge:
            vingancas = self._daily_ids(attacker, "vingancas_data",
                                        "vingancas_disponiveis", today)
            if target.user_id in vingancas:
                vingancas.remove(target.user_id)
            attacker.vingancas_data = today
            attacker.vingancas_disponiveis = vingancas
        else:
            vingancas = self._daily_ids(target, "vingancas_data",
                                        "vingancas_disponiveis", today)
            if attacker.user_id not in vingancas:
                vingancas.append(attacker.user_id)
            target.vingancas_data = today
            target.vingancas_disponiveis = vingancas

    def attempt_robbery(
        self,
        attacker: User,
        target: User,
        rng: Optional[random.Random] = None,
        revenge: bool = False,
    ) -> Tuple[User, User, str]:
        """Tenta roubar ``target``; devolve (atacante, alvo, mensagem).

        Validações (tentativa inválida NÃO consome chance, escudo nem
        moedas, e não chama o RNG): auto-roubo; atacante sem saldo
        (``saldo <= 0``); alvo sem saldo (``saldo <= 0``); atacante sem
        chances após o reset por tempo. Só uma tentativa válida consome
        exatamente 1 chance.

        Sem escudo: 50% de sucesso. Sucesso transfere do alvo ao
        atacante um inteiro uniforme entre 15% e 100% do saldo do alvo;
        falha transfere do atacante ao alvo entre 15% e 100% do saldo
        do atacante. Quem perde pode zerar, nunca negativar.
        O mesmo valor sai de um e entra no outro: a soma dos saldos é
        conservada e nenhum saldo fica negativo. ``rng`` por chamada
        tem precedência sobre o injetado no construtor.
        """
        # Validações sem efeito colateral vêm antes do reset por tempo,
        # para uma tentativa inválida não mutar nada.
        if attacker.user_id == target.user_id:
            return attacker, target, "Você não pode roubar a si mesmo."

        today = self._today_bv()
        if revenge:
            vingancas = self._daily_ids(attacker, "vingancas_data",
                                        "vingancas_disponiveis", today)
            if target.user_id not in vingancas:
                return attacker, target, (
                    "Você não tem vingança contra essa pessoa hoje. "
                    "O contra-ataque só existe contra quem te atacou hoje.")
            # Vingança pode ser tentada mesmo com saldo zerado (foi o
            # atacante que te zerou): se falhar, perde 0.
        elif attacker.saldo <= 0:
            return attacker, target, "Você precisa ter saldo para tentar roubar."

        if target.saldo <= 0:
            return attacker, target, "O alvo não tem saldo disponível para roubo."

        if not revenge:
            alvos_hoje = self._daily_ids(attacker, "ataques_data",
                                         "ataques_alvos_hoje", today)
            if target.user_id in alvos_hoje:
                return attacker, target, (
                    "Você já roubou essa pessoa hoje. "
                    "A mesma pessoa só pode ser roubada 1x por dia.")

        # Reset das chances do atacante se necessário (por tempo, não é consumo)
        self.reset_roubos_if_needed(attacker)

        if not revenge and attacker.roubos <= 0:
            return attacker, target, "Você não tem mais chances para roubar. Aguarde o reset."

        active_rng = rng if rng is not None else self.rng

        # Amuleto (loja) bloqueia sem perda de moedas, se não há escudo.
        inventario = getattr(target, "inventario", {}) or {}
        if target.escudo <= 0 and int(inventario.get("amuleto", 0) or 0) > 0:
            inventario["amuleto"] = int(inventario["amuleto"]) - 1
            if inventario["amuleto"] <= 0:
                inventario.pop("amuleto", None)
            target.inventario = inventario
            if not revenge:
                attacker.roubos -= 1
            self._register_attack(attacker, target, today, revenge)
            return attacker, target, "O amuleto do alvo bloqueou o roubo e foi consumido. Você perdeu 1 chance, sem perder moedas."

        # Escudo consome 1, mas não é bloqueio absoluto: há chance de
        # quebrar o escudo e roubar na mesma ação.
        if target.escudo > 0:
            target.escudo = min(target.escudo, self.max_shields) - 1
            if not revenge:
                attacker.roubos -= 1
            if active_rng.random() < self.shield_break_probability:
                amount = _robbery_amount(active_rng, target.saldo)
                target.saldo -= amount
                attacker.saldo += amount
                self._register_attack(attacker, target, today, revenge)
                return (
                    attacker, target,
                    f"💥 Você QUEBROU o escudo de {target.user_name or target.user_id} "
                    f"e roubou {amount} moeda{'' if amount == 1 else 's'} na mesma ação!",
                )
            loss = _robbery_amount(active_rng, attacker.saldo)
            attacker.saldo -= loss
            target.saldo += loss
            self._register_attack(attacker, target, today, revenge)
            return (
                attacker, target,
                f"🛡️ Você tentou quebrar o escudo de {target.user_name or target.user_id}, "
                f"falhou e foi bloqueado: o alvo consumiu 1 escudo e você perdeu "
                f"{loss} moeda{'' if loss == 1 else 's'} para ele.",
            )

        # Sem escudo: 50% de sucesso (ver docstring). Sorteia tudo antes
        # de mutar: se o RNG levantar, chances e saldos ficam intactos.
        success = active_rng.random() < self.robbery_success_probability
        loser_balance = target.saldo if success else attacker.saldo
        amount = _robbery_amount(active_rng, loser_balance)

        if not revenge:
            attacker.roubos -= 1
        self._register_attack(attacker, target, today, revenge)
        if success:
            target.saldo -= amount
            attacker.saldo += amount
            msg = (
                f"Roubo bem-sucedido! Você ganhou {amount} moedas de {target.user_name or target.user_id}."
            )
            return attacker, target, msg
        else:
            attacker.saldo -= amount
            target.saldo += amount
            msg = (
                f"Roubo falhou! Você perdeu {amount} moedas para {target.user_name or target.user_id}."
            )
            return attacker, target, msg