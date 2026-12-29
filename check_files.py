import importlib.util
from pathlib import Path

# Load resume-analyzer.py as a module (its hyphen in the name blocks a normal import)
spec = importlib.util.spec_from_file_location("ra", Path(__file__).resolve().parent / "resume-analyzer.py")
ra = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ra)

folder = Path(__file__).resolve().parent
for path in sorted(folder.iterdir()):
    if path.is_file() and path.suffix.lower() in ra.SUPPORTED_EXTENSIONS:
        try:
            text = ra.FileHandler().extract_text(path.name, path.read_bytes())
            words = len(text.split())
            preview = " ".join(text.split())[:120]
            print(f"OK    {path.name}: {words} words")
            print(f"      preview: {preview}")
        except ra.ResumeFileError as exc:
            print(f"FAIL  {path.name}: {exc}")