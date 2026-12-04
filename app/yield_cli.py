"""Offline yield scenario preview. Never writes to Supabase."""
import argparse
import json
from pathlib import Path
from app.yield_engine import simulate


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input', required=True, type=Path)
    args = p.parse_args()
    try:
        config = json.loads(args.input.read_text(encoding='utf-8'))
        result = simulate(config)
    except (ValueError, ArithmeticError, KeyError, TypeError, OSError) as exc:
        p.error(str(exc))
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
