"""A keyword check for danger, as a second safety net behind the model.

It leans towards false alarms: a needless check by a person costs little.
"""

import re
import unicodedata

DANGER = re.compile(
    r"burn(ing|t|ed)?\b|smok(e|ing|y)\b|spark|on fire|caught fire|\bflames?\b|electric shock|\bshocks?\b"
    r"|gas (is )?leak|smell(s|ing)? (of |like )?gas|gas smell"
    # Hinglish. "jal" alone also means water, so only the burning forms count.
    r"|\bjal(ne|i|a|ti|ta)\b|\bjal (rah|gay)|dhu(a|aa|an|aan|wa|waan)\b|chingari|\baag\b"
    r"|curr?ent (lag|maar|mar|aa)|jhatka|gas ki (smell|badbu|boo)"
    # Hindi. बिजली (electricity) contains जली, and आगे (ahead) contains आग.
    r"|जलने|(?<!बि)जली|जला|जलती|जल (रह|गय)|धुआ|धुंआ|धुँआ|चिंगारी|चिनगारी|आग(?=[\s।,.!?]|$)|करंट|करेंट|झटका|झटके|गैस की (बदबू|बू|गंध|स्मेल)|गैस लीक",
    re.IGNORECASE,
)


def mentions_danger(text: str) -> bool:
    return bool(DANGER.search(unicodedata.normalize("NFC", text)))
