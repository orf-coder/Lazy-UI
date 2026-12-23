"""Text helpers shared by indexing, search and generation (English and Urdu)."""

import re
import unicodedata

ARABIC = r"\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF"

# PDFs often store Urdu as positional glyphs and English "fi" as one ligature.
_PRESENTATION_FORMS = re.compile(r"[\uFB00-\uFB06\uFB50-\uFDFF\uFE70-\uFEFC]")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufeff\u00ad\ud800-\udfff]")

# Arabic letters that are commonly typed in place of their Urdu equivalents.
_URDU_VARIANTS = str.maketrans({"ي": "ی", "ى": "ی", "ك": "ک", "ه": "ہ", "ة": "ہ", "٫": "."})

_ARABIC_CHAR = re.compile(f"[{ARABIC}]")
_TOKEN = re.compile(r"\d+(?:\.\d+)+|\w+")

_STOPWORDS = """
a an the of in on at to for from by with and or is are was were be been it its this that these those
as do does did how what which who whom when where why many much than then their there has have had
will would can could should not no if about into per any all
کا کی کے کو میں سے پر نے ہے ہیں تھا تھی تھے ہو ہوا ہوئی ہوئے اور یا یہ وہ اس ان کہ جو تک بھی ایک گیا گئی گئے
کیا کون کب کہاں کیوں کیسے کتنا کتنی کتنے کس لیے لئے ساتھ کر کرنا کرنے کرتا کرتی کرتے رہا رہی رہے جاتا جاتی جاتے
"""


# Words that mark Roman Urdu. Ones that are also English ("is", "main", "par", "to") are left out.
_ROMAN_CLEAR = set("""
kya kia hai hain hay kyun kyon kyu kaise kaisay kaisa kaisi kaun kon kahan kab kitna kitni kitne kis kisne kaunsa
konsa konsi nahi nahin nahe mein tha thi thay hua hui hue huwa raha rahi rahe karna karne karta karti karte karo
kiya gaya gayi gaye batao bataen bataye bataiye samjhao aur yeh woh iska iski iske uska uski uske inka unka
jata jati jate wala wali wale liye zyada sabse matlab kuch
""".split())
_ROMAN_SHORT = set("ka ki ke ko se ne ye wo jo bhi har ek".split())
_ENGLISH = set("""
the what which who whom when where why how of in and are was were does did do for from with this that these those
a an it its can could should would many much
""".split())


def clean(text: str) -> str:
    """Make extracted text safe to store and display without changing its meaning."""
    text = _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    return _PRESENTATION_FORMS.sub(lambda m: unicodedata.normalize("NFKC", m[0]), text)


def normalize(text: str) -> str:
    """Fold case, digits, diacritics and spelling variants, for matching only."""
    decomposed = unicodedata.normalize("NFKD", text)
    letters = "".join(
        str(unicodedata.digit(c)) if c.isdigit() else c
        for c in decomposed
        if unicodedata.category(c) not in ("Mn", "Cf")
    )
    return letters.translate(_URDU_VARIANTS).lower()


def squash(text: str) -> str:
    """Letters and digits only, normalised: for finding a text whatever its spacing."""
    basic = "".join(c for c in text if c < "\ud800" or "\ue000" <= c <= "\uffff")  # PDFs may split rarer symbols
    return "".join(c for c in normalize(basic) if c.isalnum())


def is_arabic_letter(char: str) -> bool:
    return _ARABIC_CHAR.match(char) is not None and unicodedata.category(char)[0] in "LM"


_STOP = set(normalize(_STOPWORDS).split()) | _ROMAN_CLEAR | _ROMAN_SHORT


def search_tokens(text: str) -> list[str]:
    """Distinct keywords, normalised identically for documents and questions."""
    words = _TOKEN.findall(normalize(text))
    return sorted({w for w in words if w not in _STOP and (len(w) > 1 or w.isdigit())})


def detect_language(text: str) -> str:
    """'ur' (Urdu script), 'roman' (Urdu in Latin letters) or 'en'."""
    urdu = len(re.findall(f"[{ARABIC}]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if urdu and urdu / (urdu + latin) >= 0.3:
        return "ur"
    words = re.findall(r"[a-z']+", text.lower())
    clear = sum(w in _ROMAN_CLEAR for w in words)
    roman = clear + sum(w in _ROMAN_SHORT for w in words)
    english = sum(w in _ENGLISH for w in words)
    return "roman" if (clear or roman >= 2) and roman > english else "en"


def has_roman_urdu(text: str) -> bool:
    return any(w in _ROMAN_CLEAR | _ROMAN_SHORT for w in re.findall(r"[a-z']+", text.lower()))
