"""Persistência de usuários: lock, escrita atômica, backup e transações.

Problemas corrigidos (frente 7):
- Sem trava: operações concorrentes (load-modify-save) perdiam atualizações.
- Escrita não atômica: crash no meio do ``write_text`` truncava o arquivo.
- JSON corrompido retornava ``{}`` e o próximo save apagava TODOS os dados.
- Roubo/doação gravavam atacante e alvo em dois upserts separados, com
  janela de inconsistência entre eles.

Garantias:
- Um ``threading.RLock`` por caminho de arquivo (compartilhado entre
  instâncias de ``UserStorage`` apontando para o mesmo arquivo) serializa
  toda operação load-modify-save.
- Escrita atômica: grava em arquivo temporário no mesmo diretório, faz
  ``fsync`` e ``os.replace`` (rename atômico). Crash no meio deixa o
  arquivo anterior intacto; o temporário é removido.
- Após cada save bem-sucedido, ``<arquivo>.bak`` recebe a mesma cópia
  (também via temp+replace). Se o principal estiver corrompido, ele é
  movido para quarentena (``<arquivo>.corrupt-<timestamp>-...``, nunca
  apagado) e os dados são restaurados do ``.bak``.
- API transacional para gravar vários usuários num único save:
  ``update(fn)``/``transact(fn)`` (dict cru), ``transact_users(fn)``
  (dict de ``User``), ``upsert_many(users)`` e o context manager
  ``transaction()``.

Limitação conhecida: o lock é intra-processo (threads). Dois processos
escrevendo no mesmo arquivo ao mesmo tempo ainda podem se sobrescrever
(a escrita continua atômica, sem arquivo truncado). Para multi-processo
seria preciso um lock de arquivo (ex.: ``fcntl.flock``) — fora do escopo.
"""
import copy
import logging
import json
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Dict, Iterable, Iterator, Optional, TypeVar

from battle_royale.domain.user import User
import battle_royale.domain.ranking as _ranking

logger = logging.getLogger(__name__)
_GROUP_UNSET = object()


def _users_from_raw(data):
    users = {}
    for k, v in data.items():
        if isinstance(k, str) and k.startswith("_"):
            continue  # chaves internas (ex.: "_loans"), não são usuários
        try:
            users[k] = User.from_dict(v)
        except Exception:
            logger.warning('registro de usuário inválido ignorado: %r', k)
    return users
from battle_royale.core.config import USERS_FILE

T = TypeVar("T")

# Um RLock por caminho resolvido, compartilhado entre instâncias.
_LOCKS: Dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(path: Path) -> threading.RLock:
    key = str(path.resolve())
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _LOCKS[key] = lock
        return lock


class UserStorage:
    def __init__(self, file_path: Optional[str] = None) -> None:
        self.file_path = Path(file_path or USERS_FILE)
        self.backup_path = self.file_path.with_name(self.file_path.name + ".bak")
        self._lock = _lock_for(self.file_path)
        self._local = threading.local()

    # ------------------------------------------------------------------
    # Internos (chamar sempre com o lock adquirido)
    # ------------------------------------------------------------------
    @staticmethod
    def _parse(raw: bytes) -> Dict[str, dict]:
        """Decodifica e valida a estrutura; levanta ValueError se inválida."""
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("top-level JSON não é um objeto")
        for key, value in data.items():
            if isinstance(key, str) and key.startswith("_"):
                continue  # estado interno (ex.: "_loans": lista)
            if not isinstance(value, dict):
                raise ValueError(f"registro {key!r} não é um objeto")
        return data

    def _quarantine(self, path: Path) -> Optional[Path]:
        """Move arquivo corrompido para quarentena (nunca apaga)."""
        stamp = time.strftime("%Y%m%dT%H%M%S")
        for attempt in range(100):
            dest = path.with_name(
                f"{path.name}.corrupt-{stamp}-{os.getpid()}-{attempt}"
            )
            if not dest.exists():
                try:
                    os.replace(path, dest)
                    return dest
                except OSError:
                    return None
        return None

    def _atomic_write(self, path: Path, payload: bytes) -> None:
        """Temp no mesmo diretório + fsync + os.replace (+fsync do diretório)."""
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(path.parent), prefix=path.name + ".tmp-"
        )
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        # fsync do diretório para o rename sobreviver a crash (best-effort).
        try:
            dir_fd = os.open(str(path.parent), os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass

    def _save_locked(self, data: Dict[str, dict], *, update_backup: bool = True) -> None:
        if not isinstance(data, dict):
            raise TypeError("data deve ser um dict")
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._atomic_write(self.file_path, payload)
        if update_backup:
            try:
                self._atomic_write(self.backup_path, payload)
            except OSError:
                # O principal já foi gravado; backup desatualizado (mas
                # válido) é melhor que falhar um save que já aconteceu.
                pass

    def _load_locked(self) -> Dict[str, dict]:
        if self.file_path.exists():
            try:
                return self._parse(self.file_path.read_bytes())
            except (ValueError, UnicodeDecodeError, OSError):
                # Corrompido: quarentena (preserva os bytes) e tenta backup.
                self._quarantine(self.file_path)
        if self.backup_path.exists():
            try:
                data = self._parse(self.backup_path.read_bytes())
            except (ValueError, UnicodeDecodeError, OSError):
                self._quarantine(self.backup_path)
                return {}
            # Restaura o principal a partir do backup (sem tocar no .bak).
            try:
                self._save_locked(data, update_backup=False)
            except OSError:
                pass
            return data
        return {}

    def _check_not_in_transaction(self, op: str) -> None:
        if getattr(self._local, "in_transaction", False):
            raise RuntimeError(
                f"{op}() dentro de uma transação leria/gravaria fora dela; "
                "use o dict recebido pela função da transação"
            )

    # ------------------------------------------------------------------
    # API original (compatível)
    # ------------------------------------------------------------------
    def load(self) -> Dict[str, dict]:
        with self._lock:
            return self._load_locked()

    def save(self, data: Dict[str, dict]) -> None:
        with self._lock:
            self._check_not_in_transaction("save")
            self._save_locked(data)

    def get(self, user_id: int) -> Optional[User]:
        with self._lock:
            self._check_not_in_transaction("get")
            raw = self._load_locked().get(str(user_id))
            if not raw:
                return None
            try:
                return User.from_dict(raw)
            except Exception:
                logger.warning('registro inválido para user_id=%r ignorado', user_id)
                return None

    def get_by_username(self, username: str, group_id=_GROUP_UNSET) -> Optional[User]:
        """Busca por @username (case-insensitive).

        Com ``group_id`` (uso em comandos de jogo): só dentro do grupo;
        ``group_id=None`` explícito é fail-closed. Sem o argumento mantém
        busca global legada — não usar em comandos.
        """
        if not username:
            return None
        with self._lock:
            self._check_not_in_transaction("get_by_username")
            users = list(_users_from_raw(self._load_locked()).values())
            if group_id is _GROUP_UNSET:
                return _ranking.find_by_username_global(users, username)
            return _ranking.find_target_in_group(users, username, group_id)

    def users_in_group(self, group_id):
        with self._lock:
            self._check_not_in_transaction("users_in_group")
            users = list(_users_from_raw(self._load_locked()).values())
            return _ranking.users_in_group(users, group_id)

    def top10(self, group_id, limit: int = 10):
        with self._lock:
            self._check_not_in_transaction("top10")
            users = list(_users_from_raw(self._load_locked()).values())
            return _ranking.rank_users(users, group_id, limit=limit)

    def upsert(self, user: User) -> None:
        self.upsert_many([user])

    def add_if_absent(self, user: User) -> bool:
        with self._lock:
            self._check_not_in_transaction("add_if_absent")
            data = self._load_locked()
            key = str(user.user_id)
            if key in data:
                return False
            data[key] = user.to_dict()
            self._save_locked(data)
            return True

    def all_users(self) -> Dict[str, User]:
        with self._lock:
            self._check_not_in_transaction("all_users")
            return _users_from_raw(self._load_locked())

    # ------------------------------------------------------------------
    # API transacional (novo): vários usuários, um único save atômico
    # ------------------------------------------------------------------
    def upsert_many(self, users: Iterable[User]) -> None:
        """Grava vários usuários num único load+save (ex.: atacante+alvo)."""
        users = list(users)
        with self._lock:
            self._check_not_in_transaction("upsert_many")
            data = self._load_locked()
            for user in users:
                data[str(user.user_id)] = user.to_dict()
            self._save_locked(data)

    def update(self, fn: Callable[[Dict[str, dict]], T]) -> T:
        """Transação sobre o dict cru ``{user_id: registro}``.

        ``fn`` recebe uma cópia profunda dos dados e a muta. Se ``fn``
        levantar exceção ou retornar ``False``, nada é gravado (abort).
        Caso contrário tudo é gravado num único save atômico e o retorno
        de ``fn`` é devolvido. O lock é mantido durante ``fn`` inteiro,
        então leitura+decisão+escrita são indivisíveis entre threads.
        """
        with self._lock:
            self._check_not_in_transaction("update")
            data = copy.deepcopy(self._load_locked())
            self._local.in_transaction = True
            try:
                result = fn(data)
            finally:
                self._local.in_transaction = False
            if result is False:
                return result
            self._save_locked(data)
            return result

    # Alias com nome explícito.
    transact = update

    def transact_users(self, fn: Callable[[Dict[str, User]], T]) -> T:
        """Transação sobre ``Dict[str, User]`` (chave = str(user_id)).

        Ideal para roubo/doação: mute atacante e alvo no dict recebido;
        ambos são gravados num único save. Retornar ``False`` ou levantar
        exceção aborta sem gravar nada. Inserções/remoções no dict são
        refletidas (a chave é renormalizada para ``str(user.user_id)``).
        """
        def _apply(data: Dict[str, dict]):
            users = _users_from_raw(data)
            result = fn(users)
            if result is False:
                return False
            # Chaves internas (ex.: "_loans") não são usuários e sobrevivem
            # à transação; só os registros de usuário são reescritos.
            preserved = {k: v for k, v in data.items()
                         if isinstance(k, str) and k.startswith("_")}
            data.clear()
            data.update(preserved)
            for user in users.values():
                data[str(user.user_id)] = user.to_dict()
            return result

        return self.update(_apply)

    @contextmanager
    def transaction(self) -> Iterator[Dict[str, dict]]:
        """``with storage.transaction() as data: ...`` — save único na saída.

        Se o bloco levantar exceção, nada é gravado. O lock é mantido
        durante todo o bloco.
        """
        with self._lock:
            self._check_not_in_transaction("transaction")
            data = copy.deepcopy(self._load_locked())
            self._local.in_transaction = True
            try:
                yield data
            finally:
                self._local.in_transaction = False
            self._save_locked(data)


