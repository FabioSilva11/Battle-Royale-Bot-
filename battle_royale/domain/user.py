"""Modelo de usuário do Battle Royale Bot (moeda virtual).

Saneamento (idêntico ao construir, ao carregar e ao salvar)
-----------------------------------------------------------
``User(...)``, ``User.from_dict(d)`` e ``user.to_dict()`` passam todos por
``User.normalize()``. Não existe caminho que aceite um valor e outro que o
mascare: o objeto em memória e o dict persistido em ``usuarios.json`` são
sempre iguais (``to_dict()`` re-normaliza e grava de volta no próprio objeto,
então até uma mutação posterior inválida, ex. ``u.saldo = -5``, é corrigida
no objeto e no dict ao mesmo tempo — nunca só no dict).

Regras por campo:

- ``user_id``: obrigatório, inteiro > 0 (aceita ``"123"`` e ``123.0``).
  Ausente/inválido/``bool``/<= 0 levanta ``ValueError`` com mensagem clara —
  identidade não se inventa, e o storage é chaveado por ela.
- ``group_id``: ``None`` ou inteiro (pode ser negativo: supergrupos do
  Telegram). Inválido vira ``None``.
- ``nome``/``sobrenome``/``user_name``: ``str`` não-vazia (trim) ou ``None``;
  outro tipo vira ``None``. ``user_name`` perde um ``@`` inicial (o storage
  compara sem ``@``).
- Inteiros de jogo (``saldo``, ``roubos``, ``recebimentos_hoje``, ``cofre``,
  ``roleta_*``): aceita ``int``, ``float`` integral e string numérica
  (``"150"``); ``bool``, float fracionário, NaN/inf, texto lixo, ``None`` e
  outros tipos viram 0 (nunca o default de usuário novo: valor corrompido
  não fabrica saldo). Negativos são clampados para 0.
  Sem teto superior (bônus podem passar do valor base de reset).
- ``escudo``: como acima, clampado em ``[0, MAX_SHIELDS]`` lido de
  ``config.MAX_SHIELDS`` a cada normalização (sem hardcoded); se o config
  estiver ausente/inválido, o teto é 3.
- Datas: ``last_roubo_reset`` precisa ser datetime ISO válido (aceita
  sufixo ``Z``); ``recebimentos_data``, ``raffle_last_date`` e
  ``roleta_data`` precisam ser data ISO ``YYYY-MM-DD`` (datetime ISO é
  reduzido à data). Inválido vira ``None`` (= "nunca aconteceu", que os
  resets diários já tratam).
- ``inventory``: ``dict`` item(str) -> quantidade(int >= 0). Quantidades
  seguem a regra dos inteiros (negativa clampa em 0 e a chave é mantida);
  entradas com chave não-str ou quantidade ilegível são descartadas.
- ``banned``: ``bool``; aceita também 0/1 e ``"true"``/``"false"``/``"1"``/
  ``"0"``. Qualquer outra coisa vira ``False``.
- ``roleta_historico``: ``list`` de ``dict``s com valores primitivos
  JSON-safe (str/int/float/bool/None); entradas/valores fora disso são
  descartados e só os últimos ``ROLETA_HISTORICO_MAX`` itens são mantidos,
  para o arquivo não crescer sem limite.
- Chaves desconhecidas no dict carregado são preservadas em ``_extra`` e
  reemitidas por ``to_dict()`` (campos canônicos vencem em caso de colisão),
  para uma frente não apagar campos gravados por outra versão/frente.

Defaults e compatibilidade
--------------------------
Construtor (usuário novo): ``saldo=100``, ``roubos=5``, ``escudo=1``.
``from_dict`` com campo numérico ausente usa 0 (comportamento legado do
``usuarios.json`` antigo): campo apagado de um usuário existente não concede
saldo/chances de graça. Arquivos antigos sem os campos novos carregam com
os defaults abaixo e, ao salvar, ganham os campos novos (migração suave).

Campos novos (retrocompatíveis, todos com default):
``cofre=0``, ``inventory={}``, ``banned=False``, ``raffle_last_date=None``,
``roleta_data=None``, ``roleta_giros_hoje=0``, ``roleta_total_giros=0``,
``roleta_total_apostado=0``, ``roleta_total_ganho=0`` (bruto, >= 0) e
``roleta_historico=[]``. Na carga, um objeto aninhado ``roleta``/``roulette``
com essas chaves (sem o prefixo ``roleta_`` ou com) também é aceito; o
formato canônico gravado é sempre o plano acima, e campo plano vence o
aninhado.
"""

import math
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Dict, List, Optional

try:  # config não importa models: sem ciclo. Fallback se ausente/quebrado.
    import battle_royale.core.config as _config
except Exception:  # pragma: no cover - exercitado só sem config.py
    _config = None

ROLETA_HISTORICO_MAX = 50
_DEFAULT_MAX_SHIELDS = 3


def _max_shields() -> int:
    """Teto de escudos vigente (config.MAX_SHIELDS), nunca hardcoded aqui."""
    raw = getattr(_config, "MAX_SHIELDS", _DEFAULT_MAX_SHIELDS)
    value = _coerce_int(raw)
    return value if value is not None and value >= 0 else _DEFAULT_MAX_SHIELDS


def _coerce_int(value: Any) -> Optional[int]:
    """int/float-integral/string-numérica -> int; resto -> None (bool incluso)."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if math.isfinite(value) and value.is_integer() else None
    if isinstance(value, str):
        try:
            return int(value.strip(), 10)
        except ValueError:
            return None
    return None


def _non_negative_int(value: Any, default: int = 0) -> int:
    coerced = _coerce_int(value)
    return max(0, coerced) if coerced is not None else default


def _optional_str(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def _optional_date(value: Any) -> Optional[str]:
    """Data ISO YYYY-MM-DD válida ou None (datetime ISO reduz à data)."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        pass
    parsed = _parse_datetime(text)
    return parsed.date().isoformat() if parsed else None


def _parse_datetime(text: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text)
    except ValueError:
        return None


def _optional_datetime(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if _parse_datetime(text) else None


def _coerce_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1"):
            return True
        if lowered in ("false", "0"):
            return False
    return False


def _sanitize_inventory(value: Any) -> Dict[str, int]:
    if not isinstance(value, dict):
        return {}
    clean: Dict[str, int] = {}
    for key, qty in value.items():
        if not isinstance(key, str) or not key.strip():
            continue
        coerced = _coerce_int(qty)
        if coerced is not None:
            clean[key.strip()] = max(0, coerced)
    return clean


def _sanitize_historico(value: Any) -> List[Dict[str, Any]]:
    if not isinstance(value, list):
        return []
    clean: List[Dict[str, Any]] = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        clean.append({
            k: v for k, v in entry.items()
            if isinstance(k, str)
            and (v is None or isinstance(v, (str, bool, int))
                 or (isinstance(v, float) and math.isfinite(v)))
        })
    return clean[-ROLETA_HISTORICO_MAX:]


def _json_safe(value: Any, depth: int = 0) -> Any:
    """Cópia JSON-safe de chaves desconhecidas; não-serializável vira None/drop."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if depth >= 5:
        return None
    if isinstance(value, dict):
        return {k: _json_safe(v, depth + 1) for k, v in value.items() if isinstance(k, str)}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v, depth + 1) for v in value]
    return None


def _sanitize_id_list(value: Any) -> List[int]:
    """Lista de user_ids: inteiros > 0, únicos, teto de 200 entradas."""
    if not isinstance(value, (list, tuple)):
        return []
    out: List[int] = []
    for item in value:
        uid = _coerce_int(item)
        if uid is not None and uid > 0 and uid not in out:
            out.append(uid)
        if len(out) >= 200:
            break
    return out


_KNOWN_KEYS = {
    "group_id", "user_id", "nome", "sobrenome", "user_name", "saldo",
    "roubos", "escudo", "last_roubo_reset", "recebimentos_data",
    "recebimentos_hoje", "recebimentos_valor_hoje", "cofre", "inventario", "inventory",
    "transacoes", "resgate_data", "banned", "raffle_last_date",
    "roleta_data", "roleta_giros_hoje", "roleta_total_giros",
    "roleta_total_apostado", "roleta_total_ganho", "roleta_historico",
    "roleta", "roulette", "reset_ataques_data", "reset_ataques_hoje",
    "sorteio_extras", "sorteio_extras_data", "sorteio_extras_hoje",
    "ataques_data", "ataques_alvos_hoje", "vingancas_data",
    "vingancas_disponiveis",
}


@dataclass
class User:
    group_id: Optional[int]
    user_id: int
    nome: Optional[str]
    sobrenome: Optional[str]
    user_name: Optional[str]
    saldo: int = 100
    roubos: int = 5
    escudo: int = 1
    last_roubo_reset: Optional[str] = None
    recebimentos_data: Optional[str] = None
    recebimentos_hoje: int = 0
    recebimentos_valor_hoje: int = 0
    # Campos novos (frentes 13/14 e moderação): defaults retrocompatíveis.
    cofre: int = 0
    inventario: Dict[str, int] = field(default_factory=dict)
    transacoes: List[Dict[str, Any]] = field(default_factory=list)
    resgate_data: Optional[str] = None
    banned: bool = False
    raffle_last_date: Optional[str] = None
    roleta_data: Optional[str] = None
    roleta_giros_hoje: int = 0
    roleta_total_giros: int = 0
    roleta_total_apostado: int = 0
    roleta_total_ganho: int = 0
    roleta_historico: List[Dict[str, Any]] = field(default_factory=list)
    # Resets compráveis com moeda virtual (tetos diários na loja):
    reset_ataques_data: Optional[str] = None
    reset_ataques_hoje: int = 0
    sorteio_extras: int = 0            # participações extras disponíveis
    sorteio_extras_data: Optional[str] = None
    sorteio_extras_hoje: int = 0       # extras compradas hoje
    # Anti-repetição e vingança (regra do Fabio): ninguém rouba a mesma
    # pessoa 2x no mesmo dia; quem foi atacado ganha 1 contra-ataque
    # (vingança) contra o atacante, válido até a meia-noite.
    ataques_data: Optional[str] = None
    ataques_alvos_hoje: List[int] = field(default_factory=list)
    vingancas_data: Optional[str] = None
    vingancas_disponiveis: List[int] = field(default_factory=list)
    # Chaves desconhecidas do JSON, preservadas no round-trip (ver docstring).
    _extra: Dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def inventory(self) -> Dict[str, int]:
        return self.inventario

    @inventory.setter
    def inventory(self, value: Dict[str, int]) -> None:
        self.inventario = value

    def __post_init__(self) -> None:
        self.normalize()

    def normalize(self) -> "User":
        """Aplica o saneamento documentado no módulo, no próprio objeto."""
        user_id = _coerce_int(self.user_id)
        if user_id is None or user_id <= 0:
            raise ValueError(f"user_id inválido: {self.user_id!r} (inteiro > 0 obrigatório)")
        self.user_id = user_id
        self.group_id = _coerce_int(self.group_id)
        self.nome = _optional_str(self.nome)
        self.sobrenome = _optional_str(self.sobrenome)
        user_name = _optional_str(self.user_name)
        self.user_name = user_name[1:].strip() or None if user_name and user_name.startswith("@") else user_name
        self.saldo = _non_negative_int(self.saldo)
        self.roubos = _non_negative_int(self.roubos)
        escudo = _coerce_int(self.escudo)
        self.escudo = min(_max_shields(), max(0, escudo)) if escudo is not None else 0
        self.last_roubo_reset = _optional_datetime(self.last_roubo_reset)
        self.recebimentos_data = _optional_date(self.recebimentos_data)
        # Contagem corrompida = limite atingido (fail-closed, frente 5);
        # ausente no JSON vira 0 em from_dict antes de chegar aqui.
        _rh = self.recebimentos_hoje
        self.recebimentos_hoje = min(2, _rh) if type(_rh) is int and _rh >= 0 else 2
        self.cofre = _non_negative_int(self.cofre)
        self.inventario = _sanitize_inventory(self.inventario)
        self.transacoes = _sanitize_historico(self.transacoes)[-200:]
        _rv = self.recebimentos_valor_hoje
        self.recebimentos_valor_hoje = min(100, _rv) if type(_rv) is int and _rv >= 0 else 100
        self.resgate_data = _optional_date(self.resgate_data)
        self.banned = _coerce_bool(self.banned)
        self.raffle_last_date = _optional_date(self.raffle_last_date)
        self.roleta_data = _optional_date(self.roleta_data)
        self.roleta_giros_hoje = _non_negative_int(self.roleta_giros_hoje)
        self.roleta_total_giros = _non_negative_int(self.roleta_total_giros)
        self.roleta_total_apostado = _non_negative_int(self.roleta_total_apostado)
        self.roleta_total_ganho = _non_negative_int(self.roleta_total_ganho)
        self.roleta_historico = _sanitize_historico(self.roleta_historico)
        self.reset_ataques_data = _optional_date(self.reset_ataques_data)
        self.reset_ataques_hoje = _non_negative_int(self.reset_ataques_hoje)
        self.sorteio_extras = _non_negative_int(self.sorteio_extras)
        self.sorteio_extras_data = _optional_date(self.sorteio_extras_data)
        self.sorteio_extras_hoje = _non_negative_int(self.sorteio_extras_hoje)
        self.ataques_data = _optional_date(self.ataques_data)
        self.ataques_alvos_hoje = _sanitize_id_list(self.ataques_alvos_hoje)
        self.vingancas_data = _optional_date(self.vingancas_data)
        self.vingancas_disponiveis = _sanitize_id_list(self.vingancas_disponiveis)
        extra = _json_safe(self._extra) if isinstance(self._extra, dict) else {}
        self._extra = {k: v for k, v in extra.items() if k not in _KNOWN_KEYS}
        return self

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> "User":
        if not isinstance(data, dict):
            raise ValueError(f"usuário inválido: esperado dict, recebido {type(data).__name__}")
        # Objeto aninhado de roleta (entrada alternativa); campo plano vence.
        nested = data.get("roleta") if isinstance(data.get("roleta"), dict) else data.get("roulette")
        nested = nested if isinstance(nested, dict) else {}

        def roleta_field(name: str, default: Any) -> Any:
            if name in data:
                return data[name]
            short = name.removeprefix("roleta_")
            return nested.get(name, nested.get(short, default))

        # Numéricos ausentes = 0 (legado, sem conceder saldo/chances de graça);
        # presentes mas ilegíveis também caem para 0 no normalize().
        def legacy_int(name: str) -> Any:
            return data.get(name, 0)  # normalize: ilegivel/negativo -> 0

        return User(
            group_id=data.get("group_id"),
            user_id=data.get("user_id"),
            nome=data.get("nome"),
            sobrenome=data.get("sobrenome"),
            user_name=data.get("user_name"),
            saldo=legacy_int("saldo"),
            roubos=legacy_int("roubos"),
            escudo=legacy_int("escudo"),
            last_roubo_reset=data.get("last_roubo_reset"),
            recebimentos_data=data.get("recebimentos_data"),
            recebimentos_hoje=legacy_int("recebimentos_hoje"),
            cofre=legacy_int("cofre"),
            inventario=data.get("inventario", data.get("inventory")),
            transacoes=data.get("transacoes", []),
            resgate_data=data.get("resgate_data"),
            recebimentos_valor_hoje=legacy_int("recebimentos_valor_hoje"),
            banned=data.get("banned", False),
            raffle_last_date=data.get("raffle_last_date"),
            roleta_data=roleta_field("roleta_data", None),
            roleta_giros_hoje=roleta_field("roleta_giros_hoje", 0),
            roleta_total_giros=roleta_field("roleta_total_giros", 0),
            roleta_total_apostado=roleta_field("roleta_total_apostado", 0),
            roleta_total_ganho=roleta_field("roleta_total_ganho", 0),
            roleta_historico=roleta_field("roleta_historico", []),
            reset_ataques_data=data.get("reset_ataques_data"),
            reset_ataques_hoje=data.get("reset_ataques_hoje", 0),
            sorteio_extras=data.get("sorteio_extras", 0),
            sorteio_extras_data=data.get("sorteio_extras_data"),
            sorteio_extras_hoje=data.get("sorteio_extras_hoje", 0),
            ataques_data=data.get("ataques_data"),
            ataques_alvos_hoje=data.get("ataques_alvos_hoje", []),
            vingancas_data=data.get("vingancas_data"),
            vingancas_disponiveis=data.get("vingancas_disponiveis", []),
            _extra={k: v for k, v in data.items() if k not in _KNOWN_KEYS},
        )

    def to_dict(self) -> Dict[str, Any]:
        # Re-normaliza gravando de volta: objeto e dict nunca divergem.
        self.normalize()
        result: Dict[str, Any] = dict(self._extra)
        result.update({
            "group_id": self.group_id,
            "user_id": self.user_id,
            "nome": self.nome,
            "sobrenome": self.sobrenome,
            "user_name": self.user_name,
            "saldo": self.saldo,
            "roubos": self.roubos,
            "escudo": self.escudo,
            "last_roubo_reset": self.last_roubo_reset,
            "recebimentos_data": self.recebimentos_data,
            "recebimentos_hoje": self.recebimentos_hoje,
            "cofre": self.cofre,
            "inventario": dict(self.inventario),
            "transacoes": [dict(e) for e in self.transacoes],
            "resgate_data": self.resgate_data,
            "recebimentos_valor_hoje": self.recebimentos_valor_hoje,
            "banned": self.banned,
            "raffle_last_date": self.raffle_last_date,
            "roleta_data": self.roleta_data,
            "roleta_giros_hoje": self.roleta_giros_hoje,
            "roleta_total_giros": self.roleta_total_giros,
            "roleta_total_apostado": self.roleta_total_apostado,
            "roleta_total_ganho": self.roleta_total_ganho,
            "roleta_historico": [dict(e) for e in self.roleta_historico],
            "reset_ataques_data": self.reset_ataques_data,
            "reset_ataques_hoje": self.reset_ataques_hoje,
            "sorteio_extras": self.sorteio_extras,
            "sorteio_extras_data": self.sorteio_extras_data,
            "sorteio_extras_hoje": self.sorteio_extras_hoje,
            "ataques_data": self.ataques_data,
            "ataques_alvos_hoje": list(self.ataques_alvos_hoje),
            "vingancas_data": self.vingancas_data,
            "vingancas_disponiveis": list(self.vingancas_disponiveis),
        })
        return result
