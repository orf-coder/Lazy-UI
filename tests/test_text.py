from app.chunking import chunk_page, split_sentences
from app.text import clean, detect_language, normalize, search_tokens


def test_language_follows_script_even_with_english_terms():
    assert detect_language("What is attention?") == "en"
    assert detect_language("BERT model کیا ہے؟") == "ur"
    assert detect_language("What does the word علم mean?") == "en"
    assert detect_language("2024?") == "en"


def test_urdu_spelling_variants_match():
    assert normalize("كتاب") == normalize("کتاب")  # Arabic and Urdu kaf
    assert normalize("پاني") == normalize("پانی")
    assert normalize("عِلم") == normalize("علم")
    assert search_tokens("۲۵ فیصد") == search_tokens("25 فیصد")
    assert search_tokens("What is the cost of it?") == ["cost"]


def test_clean_repairs_pdf_glyphs_and_keeps_superscripts():
    assert clean("\ufef3\ufe8e") == "يا"
    assert clean("e\ufb03cient x² \x00") == "efficient x² "


def test_sentences_in_both_languages():
    assert split_sentences("One is 3.5 cm. Two?  Three!") == ["One is 3.5 cm.", "Two?", "Three!"]
    assert split_sentences("Khan et al. 2019 agree. See Fig. 2 too.") == ["Khan et al. 2019 agree.", "See Fig. 2 too."]
    assert split_sentences("یہ پہلا جملہ ہے۔یہ دوسرا ہے؟ ہاں۔") == ["یہ پہلا جملہ ہے۔", "یہ دوسرا ہے؟", "ہاں۔"]


def test_chunks_overlap_and_end_at_sentences():
    text = " ".join(f"یہ جملہ نمبر {n} ہے۔" for n in range(100))
    chunks = chunk_page(text, size=300, overlap=60)
    assert len(chunks) > 3
    assert all(len(c) <= 300 and c.endswith("۔") for c in chunks)
    for before, after in zip(chunks, chunks[1:]):
        assert split_sentences(after)[0] in split_sentences(before)


def test_text_without_sentence_endings_is_still_split_without_loss():
    text = "word " * 1000
    chunks = chunk_page(text, size=300, overlap=60)
    assert all(len(c) <= 300 for c in chunks)
    assert sum(c.count("word") for c in chunks) >= 1000
    assert chunk_page("  \n ", 300, 60) == []


def test_forced_cuts_in_a_long_sentence_overlap():
    from app.chunking import chunk_page

    words = [f"word{i}" for i in range(500)]
    chunks = chunk_page(" ".join(words), 900, 200)
    assert all(len(c) <= 900 for c in chunks)
    for a, b in zip(chunks, chunks[1:]):
        shared = [w for w in b.split() if w in a.split()]
        assert len(" ".join(shared)) > 150 and b.startswith(" ".join(shared))
    assert {w for c in chunks for w in c.split()} == set(words)
    assert "".join(chunk_page("x" * 2000, 900, 200)) == "x" * 2000
