"""Ranking e isolamento por grupo (frente 6).

DECISAO DE MODELO -- usuario global, consultas filtradas por grupo
==================================================================
Escolhida a opcao MENOS destrutiva entre:

(a) usuario por (group_id, user_id): saldo/escudo/roubos separados por
    grupo. Exigiria trocar a chave de ``usuarios.json`` de ``str(user_id)``
    para algo como ``f"{group_id}:{user_id}"`` e mudar TODOS os chamadores
    de ``get/upsert/add_if_absent`` (status, loja, pagamentos, jogo),
    alem de decidir o que acontece com o saldo atual ao entrar num
    segundo grupo. E o modelo certo SE o produto quiser o mesmo jogador
    com saldos independentes em varios grupos -- mas e uma migracao
    estrutural, fora do escopo desta frente.

(b) usuario global (ESCOLHIDA): a chave continua ``str(user_id)``, o
    formato de ``usuarios.json`` nao muda e nenhum chamador de
    escrita muda. O campo ``group_id`` ja gravado no registro passa a
    ser a "casa" do usuario: ranking, busca de alvo (roubo/doacao) e o
    proprio atacante/doador so valem dentro desse grupo.

Consequencias assumidas de (b), documentadas para integracao:
- Um usuario pertence a UM grupo (o do primeiro registro). Ao entrar em
  outro grupo ele nao aparece no top10 de la, nao pode ser alvo la e nao
  pode roubar/doar la (handler responde que esta registrado em outro
  grupo). O saldo e unico/global, nao por grupo.
- Registro legado com ``group_id`` ausente/None nao pertence a grupo
  nenhum (fail-closed): fica fora de todo top10 e de toda busca de alvo
  ate a migracao preencher o campo (ver ``migrate_legacy_records`` e
  MIGRACAO_GRUPOS.md).
- Se um dia (a) for adotado, a migracao e: re-chavear cada registro
  ``"123"`` -> ``"-1001:123"`` usando o ``group_id`` ja gravado nele
  (registros sem group_id vao para revisao manual/backfill antes), e
  passar group_id em get/upsert/add_if_absent. Nada neste modulo
  impede isso: as funcoes ja recebem group_id explicitamente.

Este modulo e puro (sem I/O, sem telebot): recebe iteraveis de ``User``
(qualquer objeto com group_id/user_id/user_name/nome/saldo).
"""
from typing import Dict, Iterable, List, Optional, Tuple

EMPTY_GROUP_MESSAGE = "Nenhum usuário registrado neste grupo ainda."


def normalize_username(username: Optional[str]) -> str:
    """Normaliza @username para comparacao: sem espacos, sem '@', casefold.

    Telegram trata usernames como case-insensitive; '@Ana', 'ana' e
    ' ANA ' sao a mesma pessoa. Retorna '' para entrada vazia/None.
    """
    if not username:
        return ""
    return str(username).strip().lstrip("@").strip().casefold()


def _same_group_id(a, b) -> bool:
    # group_id gravado pode vir int (normal) ou str (legado manual);
    # comparar como texto evita excluir o grupo certo por tipo.
    return a is not None and b is not None and str(a) == str(b)


def belongs_to_group(user, group_id) -> bool:
    """True somente se o usuario esta registrado exatamente neste grupo.

    group_id None (chat sem grupo / legado) nunca casa: fail-closed.
    """
    return _same_group_id(getattr(user, "group_id", None), group_id)


def users_in_group(users: Iterable, group_id) -> List:
    """Somente usuarios do grupo; grupo None/vazio -> lista vazia."""
    if group_id is None:
        return []
    return [u for u in users if belongs_to_group(u, group_id)]


def _rank_key(user, debts=None):
    # Empate deterministico: saldo LIQUIDO desc (saldo - divida ativa de
    # emprestimo: moeda emprestada nao compra topo do ranking), depois
    # @username normalizado, depois user_id asc (estavel mesmo se o
    # username mudar). Nunca depende da ordem do dict.
    name = normalize_username(getattr(user, "user_name", None))
    debt = int((debts or {}).get(int(user.user_id), 0) or 0)
    return (-(int(user.saldo) - debt), 0 if name else 1, name, int(user.user_id))


def rank_users(users: Iterable, group_id, limit: int = 10, debts=None) -> List:
    """Top ``limit`` saldos liquidos SOMENTE do grupo, ordem deterministica."""
    if limit is None or int(limit) <= 0:
        return []
    ranked = sorted(users_in_group(users, group_id),
                    key=lambda u: _rank_key(u, debts))
    return ranked[: int(limit)]


def _find_by_normalized(users: Iterable, normalized: str):
    matches = [
        u for u in users
        if normalize_username(getattr(u, "user_name", None)) == normalized
    ]
    if not matches:
        return None
    # Dado legado pode ter duplicata (ex.: 'Ana' e 'ana'); escolher de
    # forma deterministica o menor user_id, nunca o primeiro do dict.
    return min(matches, key=lambda u: int(u.user_id))


def find_target_in_group(users: Iterable, username: str, group_id):
    """Alvo de roubo/doacao: case-insensitive E somente no mesmo grupo.

    Retorna None se o username nao existe, existe so em outro grupo,
    ou group_id e None (fail-closed).
    """
    normalized = normalize_username(username)
    if not normalized or group_id is None:
        return None
    return _find_by_normalized(users_in_group(users, group_id), normalized)


def find_by_username_global(users: Iterable, username: str):
    """Busca global LEGADA (sem grupo), so para compatibilidade.

    Nao usar em roubo/doacao/top10: vaza entre grupos. Mantida para
    chamadores antigos de ``storage.get_by_username(username)`` nao
    quebrarem na integracao; novos chamadores devem passar group_id.
    """
    normalized = normalize_username(username)
    if not normalized:
        return None
    return _find_by_normalized(list(users), normalized)


def format_top10(users: Iterable, group_id, limit: int = 10, debts=None) -> str:
    """Texto do /top10 restrito ao grupo, incluindo grupo vazio.

    Com ``debts`` (user_id -> restante devido), ordena e exibe o saldo
    liquido de emprestimo, sem esconder a divida.
    """
    header = f"Top {int(limit)} saldos:" if limit else "Top 10 saldos:"
    ranked = rank_users(users, group_id, limit=limit, debts=debts)
    if not ranked:
        return f"{header}\n{EMPTY_GROUP_MESSAGE}"
    lines = [header]
    for i, u in enumerate(ranked, start=1):
        label = u.user_name or u.nome or u.user_id
        debt = int((debts or {}).get(int(u.user_id), 0) or 0)
        if debt > 0:
            lines.append(f"{i}. {label} - {int(u.saldo) - debt} "
                         f"(saldo {u.saldo}, deve {debt})")
        else:
            lines.append(f"{i}. {label} - {u.saldo}")
    return "\n".join(lines)


def migrate_legacy_records(
    data: Dict[str, dict], default_group_id=None
) -> Tuple[Dict[str, dict], Dict[str, object]]:
    """Migracao do ``usuarios.json`` atual para o modelo (b). Pura.

    - Chave NAO muda: continua ``str(user_id)``; nenhum saldo e tocado.
    - Registro com group_id: intacto.
    - Registro sem group_id (ausente/None): preenchido com
      ``default_group_id`` SOMENTE se ele for informado -- o que so e
      seguro em instalacao de grupo unico conhecido. Sem default, o
      registro fica como esta e continua fora de ranking/alvos
      (fail-closed) ate revisao manual.
    - Nao muta a entrada. Retorna (novo_dict, relatorio) com contagens
      e usernames duplicados (case-insensitive) dentro do mesmo grupo,
      para revisao antes de salvar. Quem salva e o storage (frente 7
      cuida de atomicidade); aqui nao ha I/O.
    """
    new_data: Dict[str, dict] = {}
    filled = 0
    still_missing = 0
    seen: Dict[Tuple[str, str], str] = {}
    duplicates: List[str] = []
    for key, raw in data.items():
        record = dict(raw) if isinstance(raw, dict) else raw
        if isinstance(record, dict):
            if record.get("group_id") is None:
                if default_group_id is not None:
                    record["group_id"] = default_group_id
                    filled += 1
                else:
                    still_missing += 1
            name = normalize_username(record.get("user_name"))
            gid = record.get("group_id")
            if name and gid is not None:
                seen_key = (str(gid), name)
                if seen_key in seen:
                    duplicates.append(name)
                else:
                    seen[seen_key] = key
        new_data[key] = record
    report: Dict[str, object] = {
        "total": len(data),
        "group_id_preenchidos": filled,
        "sem_group_id_restantes": still_missing,
        "usernames_duplicados_no_grupo": sorted(set(duplicates)),
    }
    return new_data, report
