from pathlib import Path


UI_TERMS_FILENAME = "renpy_ui_terms.json"

_LABELS = {
    "back": "Voltar",
    "return": "Voltar",
    "history": "Hist\u00f3ria",
    "skip": "Pular",
    "auto": "Auto",
    "auto play": "Reprodu\u00e7\u00e3o autom\u00e1tica",
    "save": "Salvar",
    "load": "Carregar",
    "menu": "Menu",
    "save game": "Salvar jogo",
    "load game": "Carregar jogo",
    "new game": "Novo jogo",
    "start": "Iniciar",
    "quit": "Sair",
    "main menu": "Menu principal",
    "preferences": "Prefer\u00eancias",
    "help": "Ajuda",
    "about": "Sobre",
}


def menu_label(file: str | Path, source: str) -> str | None:
    """Resolve an exact, untranslated label from a Ren'Py screen strings block."""
    if Path(file).name.casefold() != "screens.rpy":
        return None
    label = _LABELS.get(source.casefold())
    if label is None:
        return None
    if source.isupper():
        return label.upper()
    if source.islower():
        return label.lower()
    return label
