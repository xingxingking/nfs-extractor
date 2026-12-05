"""NFS Extractor: desktop UI by default, explicit commands for automation."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / 'vendor/tools'))
for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, 'reconfigure'):
        stream.reconfigure(encoding='utf-8')

if __name__ == '__main__':
    if len(sys.argv) == 1 or sys.argv[1:] == ['gui']:
        from directory_gui import launch
        launch()
    else:
        from core import main
        raise SystemExit(main())
