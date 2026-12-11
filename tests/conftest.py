import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))  # so tests do `import match`
sys.path.insert(0, str(HERE))                 # so tests do `from world import ...`
