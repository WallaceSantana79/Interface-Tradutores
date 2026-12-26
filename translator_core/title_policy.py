"""Engine adapters protect title fields, not matching words in dialogue."""

import re


GAME_TITLE_STATUS = "title"
_TITLE_KEYS = {
    "gametitle", "gamename", "productname", "applicationname", "applicationconfigname",
    "windowtitle", "configwindowtitle", "configname", "mproductname",
}


def is_game_title_key(key: object) -> bool:
    return isinstance(key, str) and re.sub(r"[^a-z0-9]", "", key.rsplit("}", 1)[-1].casefold()) in _TITLE_KEYS
