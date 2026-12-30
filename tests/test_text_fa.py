import pytest

from memory_os.text_fa import fold, tokens


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("كتاب علي", "کتاب علی"),
        ("می‌خواهم", "می خواهم"),
        ("نمی‌شود", "نمی شود"),
        ("کتاب‌ها", "کتاب ها"),
        ("۱۴۰۳", "1403"),
        ("٢٥٠", "250"),
        ("مُحَمَّد", "محمد"),
        ("آب", "اب"),
        ("خانۀ", "خانه"),
        ("مسئول", "مسیول"),
        ("ســـلام", "سلام"),
        ("ﺳﻼﻡ", "سلام"),
        ("Hello", "hello"),
    ],
)
def test_spelling_variants_fold_together(a, b):
    assert fold(a) == fold(b)


def test_different_words_stay_different():
    assert fold("کتاب") != fold("کباب")


def test_plurals_match_singulars():
    assert tokens("نورون‌ها و کتاب‌هایشان") == ["نورون", "و", "کتاب"]
    assert tokens("ها") == ["ها"]


def test_a_word_that_only_starts_like_the_prefix_is_not_joined():
    assert fold("قدیمی خانه") == "قدیمی خانه"
