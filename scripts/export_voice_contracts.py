import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from os_agent.voice_events import export_json_schema

DEFAULT = Path("contracts/fusion-desk-events.v1.schema.json")


def main() -> int:
    parser = argparse.ArgumentParser(description="Export fusion-desk voice event JSON Schema")
    parser.add_argument(
        "--check", action="store_true", help="exit 1 if the committed schema differs from regeneration (drift gate)"
    )
    args = parser.parse_args()

    committed = DEFAULT.read_bytes() if DEFAULT.exists() else b""
    export_json_schema(str(DEFAULT))
    regenerated = DEFAULT.read_bytes()
    if args.check and committed != regenerated:
        print(
            f"contract drift: {DEFAULT} does not match os_agent/voice_events.py — "
            f"run scripts/export_voice_contracts.py and commit the result",
            file=sys.stderr,
        )
        return 1
    print(f"schema exported: {DEFAULT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
