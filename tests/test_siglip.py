import numpy as np

from memory_os.models.siglip import CENTRES, MAX_TOKENS, SiglipEmbedder, _fixed_length, common_name


def test_the_shipped_centres_belong_to_the_default_model():
    model = SiglipEmbedder()  # loads nothing
    with np.load(CENTRES) as shipped:
        assert set(shipped) == {
            common_name(model.variant, model.precision["text"], lang) for lang in ("fa", "en")
        }


def test_token_lengths():
    assert _fixed_length([5, 6, 1]) == [5, 6, 1] + [0] * (MAX_TOKENS - 3)
    long = _fixed_length([*range(2, 100), 1])
    assert len(long) == MAX_TOKENS and long[-1] == 1
