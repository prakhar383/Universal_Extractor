from __future__ import annotations
import argparse
import multiprocessing
import sys

from .config import RunOptions
from .utils import setup_logging


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="docextract",
        description="Extract Word/Google Docs content to .md and .txt",
    )
    p.add_argument("--input-dir", required=True, metavar="DIR",
                   help="Folder to scan for .docx / .doc files")
    p.add_argument("--output-dir", default="output", metavar="DIR",
                   help="Destination folder (created if missing)")
    p.add_argument("--formats", default="md,txt",
                   help="Comma-separated output formats: md,txt (default: both)")
    p.add_argument("--recursive", action="store_true",
                   help="Descend into sub-folders")
    p.add_argument("--merge-lines", default="conservative",
                   choices=["off", "conservative", "aggressive"],
                   dest="merge_lines")
    p.add_argument("--heading-detection", default="auto",
                   choices=["auto", "on", "off"],
                   dest="heading_detection")
    p.add_argument("--include-headers-footers", action="store_true",
                   dest="include_headers_footers")
    p.add_argument("--include-footnotes", action="store_true",
                   dest="include_footnotes")
    p.add_argument("--keep-section-breaks", action="store_true",
                   dest="keep_section_breaks")
    p.add_argument("--gdocs-credentials", metavar="PATH",
                   dest="gdocs_credentials")
    p.add_argument("--gdocs-ids", metavar="FILE",
                   dest="gdocs_ids_file",
                   help="Text file of Google Doc IDs/URLs, one per line")
    p.add_argument("--workers", type=int,
                   default=max(1, multiprocessing.cpu_count()),
                   help="Parallel file workers (default = CPU count)")
    p.add_argument("--log-level", default="INFO",
                   choices=["DEBUG", "INFO", "WARNING", "ERROR"],
                   dest="log_level")
    return p


def _ocr_settings_menu(opts) -> None:
    """Sub-menu to configure OCR options."""
    from .utils.ocr import ocr_available
    while True:
        print("\n" + "=" * 51)
        print("    OCR Settings")
        print("=" * 51)
        ocr_status = "ON" if opts.ocr_enabled else "OFF"
        tesseract_status = "READY" if ocr_available() else "NOT INSTALLED"
        print(f"  Tesseract status : {tesseract_status}")
        print(f"  [1] OCR enabled  : {ocr_status}")
        print(f"  [2] Language     : {opts.ocr_lang}")
        print(f"  [3] Min confidence (0-100): {opts.ocr_min_confidence}")
        print(f"  [4] Skip decorative images: {'YES' if opts.ocr_skip_decorative else 'NO'}")
        print("  [5] Back")
        if not ocr_available():
            print("\n  ** To enable OCR, install Tesseract from:")
            print("     https://github.com/UB-Mannheim/tesseract/wiki")
            print("     Default install path: C:\\Program Files\\Tesseract-OCR")
        print("=" * 51)

        choice = input("Select (1-5): ").strip()
        if choice == "1":
            opts.ocr_enabled = not opts.ocr_enabled
            print(f"  OCR enabled: {'ON' if opts.ocr_enabled else 'OFF'}")
        elif choice == "2":
            lang = input("  Language code (e.g. eng, eng+hin, eng+fra): ").strip()
            if lang:
                opts.ocr_lang = lang
                print(f"  Language set to: {opts.ocr_lang}")
        elif choice == "3":
            try:
                val = int(input("  Min confidence (0-100): ").strip())
                opts.ocr_min_confidence = max(0, min(100, val))
                print(f"  Min confidence set to: {opts.ocr_min_confidence}")
            except ValueError:
                print("  Invalid value — must be a number 0-100.")
        elif choice == "4":
            opts.ocr_skip_decorative = not opts.ocr_skip_decorative
            print(f"  Skip decorative: {'YES' if opts.ocr_skip_decorative else 'NO'}")
        elif choice == "5":
            break
        else:
            print("  Invalid choice.")


def interactive_menu() -> None:
    import os
    from .config import RunOptions
    from .batch import run_batch, process_public_gdoc
    from .utils import setup_logging

    setup_logging("INFO")

    os.makedirs("inputs", exist_ok=True)
    os.makedirs("outputs", exist_ok=True)

    # Persistent options shared across all runs in this session
    opts = RunOptions(input_dir="inputs", output_dir="outputs")

    while True:
        print("\n" + "=" * 51)
        print("    Python Docs Extractor (Empowrd AI)")
        print("=" * 51)
        print("1. Batch extract  (inputs  →  outputs)")
        print("2. Paste a Google Docs link")
        print("3. OCR Settings")
        print("4. Exit")
        print("=" * 51)

        choice = input("Select an option (1-4): ").strip()
        if choice == "1":
            print("\nRunning extraction: .\\inputs -> .\\outputs...")
            run_batch(opts)
        elif choice == "2":
            url = input("\nEnter Google Docs link: ").strip()
            if not url:
                print("Invalid link.")
                continue
            print("\nDownloading and extracting public Google Doc...")
            res = process_public_gdoc(url, opts)
            if res["status"] == "ok":
                print("\n[SUCCESS] Document extracted successfully!")
                for path in res["outputs"]:
                    print(f"  -> {path}")
            else:
                print(f"\n[ERROR] Extraction failed: {res['error']}")
        elif choice == "3":
            _ocr_settings_menu(opts)
        elif choice == "4":
            print("\nExiting. Thank you!")
            break
        else:
            print("\nInvalid choice. Please select 1-4.")


def main(argv: list[str] | None = None) -> int:
    # If run with no command-line arguments, show interactive menu
    if argv is None and len(sys.argv) == 1:
        interactive_menu()
        return 0

    parser = build_parser()
    args = parser.parse_args(argv)

    opts = RunOptions(
        input_dir=args.input_dir,
        output_dir=args.output_dir,
        formats=[f.strip() for f in args.formats.split(",")],
        recursive=args.recursive,
        merge_lines=args.merge_lines,
        heading_detection=args.heading_detection,
        include_headers_footers=args.include_headers_footers,
        include_footnotes=args.include_footnotes,
        keep_section_breaks=args.keep_section_breaks,
        gdocs_credentials=args.gdocs_credentials,
        gdocs_ids_file=args.gdocs_ids_file,
        workers=args.workers,
        log_level=args.log_level,
    )

    setup_logging(opts.log_level)

    from .batch import run_batch
    run_batch(opts)
    return 0


if __name__ == "__main__":
    sys.exit(main())
