#!/usr/bin/env python3
"""Start the Telegram bot from its checked-in bundle segments."""
from pathlib import Path as _BundlePath

_bundle_dir = _BundlePath(__file__).resolve().parent
_bundle_parts = ("runtime_support.py", "runtime_features.py", "runtime_telegram.py")
_bundle_source = "\n".join((_bundle_dir / part).read_text(encoding="utf-8").rstrip("\n") for part in _bundle_parts) + "\n"
exec(compile(_bundle_source, __file__, "exec"), globals())
