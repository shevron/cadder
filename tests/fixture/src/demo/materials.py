"""The demo project's materials and print profile."""

from pathlib import Path

from cadder.materials import MaterialLibrary

HERE = Path(__file__).parent
LIBRARY = MaterialLibrary.beside(__file__)
PROFILE = LIBRARY.profile()
