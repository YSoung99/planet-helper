"""Package the Linux QML release archive from tracked git HEAD sources."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import sys
import tarfile

BASE = Path(__file__).resolve().parent
DEFAULT_OUTPUT = BASE / 'dist' / 'planet-helper-qml-linux.tar.gz'
REQUIRED_MEMBERS = (
    'install-linux-qml.sh',
    'qml_proto/run_compact.py',
    'qml_proto/qml_linux_updates.py',
    'requirements-linux.lock',
    'models/PP-OCRv6_rec_medium.onnx',
)


def build_archive(output=DEFAULT_OUTPUT, base=BASE):
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ['git', '-C', str(base), 'archive', '--format=tar.gz', f'--output={output}', 'HEAD'],
        check=True,
    )
    with tarfile.open(output, 'r:gz') as tar:
        names = set(tar.getnames())
    missing = [item for item in REQUIRED_MEMBERS if item not in names]
    if missing:
        raise RuntimeError(f'Missing required files in Linux archive: {missing}')
    digest = hashlib.sha256()
    with output.open('rb') as stream:
        for chunk in iter(lambda: stream.read(65536), b''):
            digest.update(chunk)
    return output, output.stat().st_size, digest.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    path, size, sha256 = build_archive(args.output)
    print(f'Linux QML archive built: {path} ({size / 1024 / 1024:.2f} MiB, sha256={sha256})')


if __name__ == '__main__':
    sys.exit(main())
