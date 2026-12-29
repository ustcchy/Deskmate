"""Prepare the CLI cache for local development builds."""
from pathlib import Path
import sys

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here.parent / 'src'))
from official import fetch

if __name__ == '__main__':
    fetch(here / 'mac.json', here.parent / '.runtime/agy')
