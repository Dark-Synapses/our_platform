"""Verify the approved Karen embedding model artifacts."""

import hashlib
from pathlib import Path

REVISION = "aa8f8b060edb00e03bfdd08813a2949946c8ba55"

EXPECTED = {
    "config.json": (
        "13582bcf2effc85b7bf3d3f5532e686bc"
        "1c9ce86bb009d10f0ec33cbe92299dd"
    ),
    "model_optimized.onnx": (
        "51f1bd0addd6e859e42c2c8021a5e5461"
        "385bb676a649f4b269aa445449f2431"
    ),
    "special_tokens_map.json": (
        "5d5b662e421ea9fac075174bb0688ee0"
        "d9431699900b90662acd44b2a350503a"
    ),
    "tokenizer.json": (
        "d241a60d5e8f04cc1b2b3e9ef7a4921b"
        "27bf526d9f6050ab90f9267a1f9e5c66"
    ),
    "tokenizer_config.json": (
        "0b29c7bfc889e53b36d9dd3e686dd430"
        "0f6525110eaa98c76a5dafceb2029f53"
    ),
}


def main():
    root = Path(
        "/app/model-cache/"
        "models--Qdrant--bge-small-en-v1.5-onnx-Q"
    )

    revision = (root / "refs/main").read_text().strip()

    if revision != REVISION:
        raise RuntimeError("Unexpected Karen model revision")

    snapshot = root / "snapshots" / revision

    for name, expected in EXPECTED.items():
        path = snapshot / name

        if not path.is_file():
            raise RuntimeError(f"Missing model artifact: {name}")

        with path.open("rb") as file:
            actual = hashlib.file_digest(file, "sha256").hexdigest()

        if actual != expected:
            raise RuntimeError(f"Model checksum mismatch: {name}")

        print(f"ARTIFACT_VERIFIED: {name}")

    print("KAREN_MODEL_INTEGRITY: PASS")


if __name__ == "__main__":
    main()
