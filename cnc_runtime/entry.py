"""Finite public command line. Starting the UI never authorizes a transfer."""
import argparse
import multiprocessing
import sys


def main(argv=None):
    parser = argparse.ArgumentParser(prog="CNC Runtime")
    parser.add_argument("--language", choices=("ru_RU", "en_US", "zh_CN"), default="ru_RU", help="Interface language")
    parser.add_argument("--demo", action="store_true", help="Use labelled synthetic camera frames")
    parser.add_argument("--host-transport", action="store_true")
    parser.add_argument("--state-output")
    parser.add_argument("--target-platform", choices=("linuxcnc", "ncstudio", "custom"), help="Offline program target")
    parser.add_argument("--target-name", default="", help="Custom platform name; requires an adapter")
    args = parser.parse_args(argv)
    if args.target_name and args.target_platform!="custom":
        parser.error("--target-name requires --target-platform custom")
    if sys.version_info < (3, 12):
        parser.error("CNC Runtime requires Python 3.12 or newer")
    multiprocessing.freeze_support()
    from .multi_ui import run
    return run(args)
