"""Install the optional local BGE question matcher from pinned safetensors."""
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2] / "weights/coach/bge-small-zh-v1.5"
REVISION = "7999e1d3359715c523056ef9478215996d62a620"
BASE = f"https://huggingface.co/BAAI/bge-small-zh-v1.5/resolve/{REVISION}/"
FILES = {
    "config.json": "3853a7979202c348751b753e36f579c41d8da7d36af617d3d907e1fc9b441f2a",
    "tokenizer_config.json": "e6f3b96db926a37d4039995fbf5ad17de158dfb8f6343d607e4dbaad18d75f5a",
    "special_tokens_map.json": "b6d346be366a7d1d48332dbc9fdf3bf8960b5d879522b7799ddba59e76237ee3",
    "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
    "vocab.txt": "45bbac6b341c319adc98a532532882e91a9cefc0329aa57bac9ae761c27b291c",
    "model.safetensors": "354763b9b1357bc9c44f62c6be2276321081ed2567773608c0d0785b61d5a026",
}


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    for name, digest in FILES.items():
        path = ROOT / name
        if path.exists():
            if sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError(f"Unexpected existing file: {path}")
            continue
        with urlopen(BASE+name, timeout=120) as response:
            data = response.read(100_000_000)
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"Checksum mismatch: {name}")
        with NamedTemporaryFile(dir=ROOT, delete=False) as temp:
            temp.write(data)
        Path(temp.name).replace(path)
    print(f"Verified {len(FILES)} files in {ROOT}")


if __name__ == "__main__":
    main()
