"""Persistência dos empréstimos, transacional com os usuários.

Os empréstimos vivem na chave ``_loans`` do MESMO arquivo JSON dos
usuários: débito automático precisa mover moedas entre devedor e
credor e baixar a dívida no mesmo save atômico — dois arquivos
separados abririam janela para debitar sem creditar (ou o contrário)
num crash. Toda operação passa por ``storage.update`` (lock +
load-modify-save indivisível) e só regrava os usuários que mudaram;
registros legados/inválidos de terceiros ficam intactos.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Tuple, TypeVar

from battle_royale.domain.loan import Loan
from battle_royale.domain.user import User

logger = logging.getLogger(__name__)
LOANS_KEY = "_loans"
T = TypeVar("T")


class LoanRepository:
    """Transações sobre (usuários por id, lista de empréstimos)."""

    def __init__(self, storage):
        self.storage = storage

    @property
    def available(self) -> bool:
        return callable(getattr(self.storage, "update", None))

    def transact(self, fn: Callable[[Dict[int, User], List[Loan]], T]) -> T:
        """Roda ``fn(users, loans)`` e grava tudo num único save.

        ``fn`` muta os objetos recebidos; retornar ``False`` aborta sem
        gravar. Só usuários alterados são regravados.
        """
        captured: Dict[str, Any] = {}

        def _apply(raw: Dict[str, Any]):
            users: Dict[int, User] = {}
            original: Dict[int, Any] = {}
            original_loans = raw.get(LOANS_KEY)
            for key, value in raw.items():
                if key == LOANS_KEY or not isinstance(value, dict):
                    continue
                try:
                    user = User.from_dict(value)
                except Exception:
                    continue  # registro inválido: preservado como está
                users[user.user_id] = user
                original[user.user_id] = value
            loans: List[Loan] = []
            for item in raw.get(LOANS_KEY) or []:
                loan = Loan.from_dict(item)
                if loan is not None:
                    loans.append(loan)
            result = fn(users, loans)
            if result is False:
                return False
            changed = False
            for user_id, user in users.items():
                data = user.to_dict()
                if original.get(user_id) != data:
                    raw[str(user_id)] = data
                    changed = True
            new_loans = [loan.to_dict() for loan in loans]
            if new_loans != (original_loans or []):
                raw[LOANS_KEY] = new_loans
                changed = True
            captured["result"] = result
            if not changed:
                # Nada mudou (ex.: varredura de débito automático sem
                # débito): aborta o save, mas devolve o resultado.
                return False
            return result

        self.storage.update(_apply)
        return captured.get("result")

    def load_loans(self) -> List[Loan]:
        """Leitura simples (sem mutação) para listagens/checagens."""
        if not self.available:
            return []
        captured: List[Loan] = []

        def _read(users, loans):
            captured.extend(loans)
            return False  # aborta: leitura não grava nada

        self.transact(_read)
        return captured
