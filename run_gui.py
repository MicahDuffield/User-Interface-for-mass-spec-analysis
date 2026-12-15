"""Open the approved GUI from this checkout without installing any packages.""" 

from pathlib import Path
import sys


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
    from app.gui_main import main

    raise SystemExit(main())
