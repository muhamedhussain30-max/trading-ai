"""
pytest configuration — adds backend app to Python path.
"""
import sys
from pathlib import Path

# Allow imports from backend/app
sys.path.insert(0, str(Path(__file__).parent.parent.parent / "backend"))
