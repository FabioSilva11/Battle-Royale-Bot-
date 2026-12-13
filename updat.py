"""Compatibilidade: ponto de entrada antigo chama main.py."""
from main import create_bot, main

if __name__ == "__main__":
    raise SystemExit(main())
