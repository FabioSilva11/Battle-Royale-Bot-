"""Estado JSON auxiliar (admin/sorteio): lock + escrita atômica + backup."""
import json
import logging
import os
import tempfile
from pathlib import Path

from battle_royale.data.user_repository import _lock_for

logger = logging.getLogger(__name__)


class JsonStateStore:
    """Estado JSON auxiliar (admin/raffle) com lock + escrita atômica + .bak."""

    def __init__(self, file_path):
        self.file_path = Path(file_path)
        self.backup_path = self.file_path.with_name(self.file_path.name + ".bak")
        self._lock = _lock_for(self.file_path)

    def load(self, default=None):
        with self._lock:
            for path in (self.file_path, self.backup_path):
                try:
                    if path.exists():
                        return json.loads(path.read_text(encoding="utf-8"))
                except Exception:
                    logger.warning("estado corrompido em %s; tentando backup", path)
            return {} if default is None else default

    def save(self, data) -> None:
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        with self._lock:
            self.file_path.parent.mkdir(parents=True, exist_ok=True)
            for path in (self.file_path, self.backup_path):
                fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
                try:
                    with os.fdopen(fd, "wb") as fh:
                        fh.write(payload); fh.flush(); os.fsync(fh.fileno())
                    os.replace(tmp, path)
                finally:
                    if os.path.exists(tmp):
                        os.unlink(tmp)
