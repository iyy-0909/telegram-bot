"""Install the pinned multilingual CTranslate2 weights during the image build."""
import hashlib
from pathlib import Path
from urllib.request import urlopen

BASE = "https://huggingface.co/Systran/faster-whisper-base/resolve/ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66"
FILES = {
    "config.json": "56a6d8110d311f19c8f0471e562832c7527f146b567275bfca59fcf7c184da9a",
    "model.bin": "d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9",
    "tokenizer.json": "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
    "vocabulary.txt": "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
}


def install(folder):
    folder.mkdir(exist_ok=True, parents=True)
    for name, digest in FILES.items():
        path = folder / name
        temp = path.with_suffix(".part")
        h = hashlib.sha256()
        with urlopen(f"{BASE}/{name}", timeout=120) as src, temp.open("wb") as dst:
            while block := src.read(1024 * 1024):
                dst.write(block)
                h.update(block)
        if h.hexdigest() != digest:
            raise RuntimeError(f"Invalid Whisper model file: {name}")
        temp.replace(path)


if __name__ == "__main__":
    install(Path("/opt/whisper-base"))
