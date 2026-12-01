"""Run the interactive upload workflow with five fictional resumes and a local gateway."""

from pathlib import Path
from tempfile import TemporaryDirectory

from .browser_flow import fixtures, server
from .gateway import NAMES


def main():
    with TemporaryDirectory(prefix="coforge-demo-") as tmp:
        root = Path(tmp)
        samples = root / "upload-these-five"
        samples.mkdir()
        for name, path in zip(NAMES, fixtures(root), strict=True):
            path.rename(samples / (name + path.suffix))
        with server(root, live=False) as url:
            print(f"Open {url}\nSelect all five files in {samples}", flush=True)
            try:
                input("Press Enter to stop the demo and remove its temporary files.\n")
            except (EOFError, KeyboardInterrupt):
                pass


if __name__ == "__main__":
    main()
