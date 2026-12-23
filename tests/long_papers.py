"""Invented 60-page papers with one known fact on each of a few pages."""

PAGES = 60

ENGLISH = {
    1: "We asked whether shaded beds raise basil yield.",
    9: "We used a randomised trial with 6 blocks.",
    22: "The sample was 1,248 beds on 13 farms.",
    41: "We found that shaded beds gave 17.5 percent more basil.",
    60: "A limitation is that only one summer was studied.",
}
URDU = {
    1: "ہمارا سوال یہ تھا کہ کیا سایہ دار کیاریاں تلسی کی پیداوار بڑھاتی ہیں۔",
    9: "ہم نے طریقہ یہ رکھا کہ ۶ حصوں میں بے ترتیب تجربہ کیا۔",
    22: "نمونے میں ۱۳ کھیتوں کی ۱۲۴۸ کیاریاں شامل تھیں۔",
    41: "ہمیں معلوم ہوا کہ سایہ دار کیاریوں میں ۱۷٫۵ فیصد زیادہ تلسی ہوئی۔",
    60: "اس تحقیق کی حد یہ ہے کہ صرف ایک موسم گرما کا مطالعہ ہوا۔",
}
FIELD_PAGES = {"question": 1, "method": 9, "data": 22, "results": 41, "limitations": 60}


def long_paper(language: str) -> list[str]:
    facts, filler = {
        "en": (ENGLISH, "Record {n} describes the soil, the weather and the watering of one plot in plain terms."),
        "ur": (URDU, "ریکارڈ {n} میں ایک کیاری کی مٹی، موسم اور پانی دینے کا حال سادہ الفاظ میں لکھا ہے۔"),
    }[language]
    pages = []
    for page in range(1, PAGES + 1):
        lines = [filler.format(n=page * 100 + i) for i in range(28)]
        if page in facts:
            lines.insert(14, facts[page])
        pages.append(" ".join(lines))
    return pages
