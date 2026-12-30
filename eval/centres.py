"""Write src/memory_os/models/centres.npz. Run again after changing the default model or its typical phrases."""

import numpy as np

from memory_os.models.siglip import CENTRES, SiglipEmbedder, common_name

model = SiglipEmbedder()
np.savez(
    CENTRES,
    **{
        common_name(model.variant, model.precision["text"], language): model.compute_common(
            language
        )
        for language in ("fa", "en")
    },
)
print(f"{CENTRES} ({CENTRES.stat().st_size} bytes)")
