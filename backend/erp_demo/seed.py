"""Seed the demo ERP from a JSON bundle on stdin (the dataset's master-data format).

python -m erp_demo.seed < bundle.json
"""

from __future__ import annotations

import json
import sys

from erp_demo.app import seed


def main() -> None:
    counts = seed(json.load(sys.stdin))
    print(json.dumps(counts))


if __name__ == "__main__":
    main()
