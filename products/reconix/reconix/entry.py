"""spark-submit entry point: spark-submit ... reconix/entry.py --run-id <id>"""
import sys

from reconix.cli import main

if __name__ == "__main__":
    sys.exit(main(["execute", *sys.argv[1:]]))
