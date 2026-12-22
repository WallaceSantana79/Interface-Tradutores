import re
from pathlib import Path


UI_TERMS_FILENAME = "renpy_ui_terms.json"

_SCREENS = {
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
    "display": "Tela",
    "window": "Janela",
    "fullscreen": "Tela cheia",
    "windowed": "Modo janela",
    "unseen text": "Texto ainda n\u00e3o lido",
    "after choices": "Ap\u00f3s as escolhas",
    "transitions": "Transi\u00e7\u00f5es",
    "text speed": "Velocidade do texto",
    "auto-forward time": "Intervalo do avan\u00e7o autom\u00e1tico",
    "music volume": "Volume da m\u00fasica",
    "sound volume": "Volume dos efeitos",
    "voice volume": "Volume das vozes",
    "mute all": "Silenciar tudo",
    "test": "Testar",
    "end replay": "Encerrar replay",
    "prefs": "Op\u00e7\u00f5es",
    "q.save": "Salvar r\u00e1p.",
    "q.load": "Carregar r\u00e1p.",
    "empty slot": "Espa\u00e7o vazio",
    "automatic saves": "Salvamentos autom\u00e1ticos",
    "quick saves": "Salvamentos r\u00e1pidos",
    "yes": "Sim",
    "no": "N\u00e3o",
}

_COMMON = {
    "quick save complete.": "Salvamento r\u00e1pido conclu\u00eddo.",
    "empty slot.": "Espa\u00e7o vazio.",
    "are you sure?": "Tem certeza?",
    "are you sure you want to delete this save?": "Quer excluir este salvamento?",
    "are you sure you want to overwrite your save?": "Quer substituir este salvamento?",
    "loading will lose unsaved progress.\\nare you sure you want to do this?":
        "Carregar o jogo descartar\u00e1 o progresso n\u00e3o salvo.\\nQuer continuar?",
    "are you sure you want to quit?": "Quer sair do jogo?",
    "are you sure you want to return to the main menu?\\nthis will lose unsaved progress.":
        "Quer voltar ao menu principal?\\nO progresso n\u00e3o salvo ser\u00e1 perdido.",
    "are you sure you want to end the replay?": "Quer encerrar o replay?",
    "are you sure you want to begin skipping?": "Quer come\u00e7ar a pular os di\u00e1logos?",
    "are you sure you want to skip to the next choice?": "Quer pular at\u00e9 a pr\u00f3xima escolha?",
    "are you sure you want to skip to unseen dialogue or the next choice?":
        "Quer pular at\u00e9 o pr\u00f3ximo di\u00e1logo n\u00e3o lido ou a pr\u00f3xima escolha?",
    "are you sure you want to skip unseen dialogue to the next choice?":
        "Quer pular os di\u00e1logos n\u00e3o lidos at\u00e9 a pr\u00f3xima escolha?",
    "skip mode": "Modo de avan\u00e7o",
    "fast skip mode": "Modo de avan\u00e7o r\u00e1pido",
    "yes": "Sim",
    "no": "N\u00e3o",
}

_TABLES = {"screens.rpy": _SCREENS, "common.rpy": _COMMON}
_PLACEHOLDER = re.compile(r"\[PLACEHOLDER_(\d+)\]")
_DATE_TAG = re.compile(r"^\{#(?:weekday(?:_short)?|month(?:_short)?|file_time)\}")
_DATE_FORMAT = re.compile(r"(?:%[-_0]?[aAbBcdDeFgGhHIjklmMnprRStTuUVwWxXyYzZ]|[\s\d,./:+-])+")
_ESCAPE = re.compile(r"(\\[nrt])")


def preserves_date(file: str | Path, source: str, placeholders: list[str] | tuple[str, ...] = ()) -> bool:
    if Path(file).name.casefold() not in _TABLES:
        return False
    raw = _PLACEHOLDER.sub(lambda m: placeholders[int(m[1])] if int(m[1]) < len(placeholders) else m[0], source)
    return bool(_DATE_TAG.match(raw) or ("%" in raw and _DATE_FORMAT.fullmatch(raw)))


def menu_label(file: str | Path, source: str, placeholders: list[str] | tuple[str, ...] = ()) -> str | None:
    """Resolve an exact term from a Ren'Py UI strings block."""
    terms = _TABLES.get(Path(file).name.casefold())
    if terms is None:
        return None
    if preserves_date(file, source, placeholders):
        return source
    if placeholders:
        return None
    label = terms.get(source.casefold())
    if label is None:
        return None
    case_text = _ESCAPE.sub("", source)
    if case_text.isupper():
        return "".join(part if i % 2 else part.upper() for i, part in enumerate(_ESCAPE.split(label)))
    if case_text.islower():
        return label.lower()
    return label
