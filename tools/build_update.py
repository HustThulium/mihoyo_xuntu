"""Build an offline in-place updater from a verified portable release ZIP."""
from __future__ import annotations

import argparse
from hashlib import file_digest
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile


UPDATER = Path(__file__).resolve().parents[1] / 'packaging/updater'


def build_update(runtime: Path) -> Path:
    match = re.fullmatch(r'RouteOverlay-v(\d+\.\d+\.\d+)-windows-x64\.zip', runtime.name)
    if not match:
        raise ValueError('Expected a versioned Windows x64 runtime ZIP.')
    version = match[1]
    expected_hash = runtime.with_suffix('.zip.sha256').read_text(encoding='ascii').split()[0]
    with runtime.open('rb') as stream:
        if file_digest(stream, 'sha256').hexdigest() != expected_hash.lower():
            raise ValueError('Runtime ZIP checksum does not match the release checksum.')

    framework = Path(os.environ['SystemRoot']) / 'Microsoft.NET/Framework64/v4.0.30319'
    compiler = framework / 'csc.exe'
    if not compiler.is_file():
        raise FileNotFoundError('The Windows .NET Framework x64 C# compiler is required.')

    output = runtime.with_name(f'RouteOverlay-Update-v{version}-windows-x64.zip')
    with TemporaryDirectory(prefix='build-updater-', dir=runtime.parent) as temporary:
        work = Path(temporary)
        exe = work / 'RouteOverlay-Updater.exe'
        subprocess.run([str(compiler), '/nologo', '/target:exe', '/platform:x64', '/optimize+',
                        '/codepage:65001', '/r:System.IO.Compression.dll', '/r:System.IO.Compression.FileSystem.dll',
                        f'/out:{exe}', str(UPDATER / 'Updater.cs')], check=True)
        archive_path = work / output.name
        with ZipFile(archive_path, 'w') as archive:
            archive.write(exe, 'RouteOverlay-Updater/RouteOverlay-Updater.exe')
            archive.write(runtime, 'RouteOverlay-Updater/payload.zip')
            archive.write(UPDATER / 'README.md', 'RouteOverlay-Updater/README.md')
            archive.writestr('RouteOverlay-Updater/payload.txt', f'{version}\n{expected_hash.lower()}\n')
            archive.writestr('RouteOverlay-Updater/online-v1', b'')
        with archive_path.open('rb') as stream:
            update_hash = file_digest(stream, 'sha256').hexdigest()
        checksum = work / f'{output.name}.sha256'
        checksum.write_text(f'{update_hash} *{output.name}\n', encoding='ascii')
        archive_path.replace(output)
        checksum.replace(output.with_suffix('.zip.sha256'))
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runtime_zip', type=lambda value: Path(value).resolve(strict=True))
    args = parser.parse_args()
    print(build_update(args.runtime_zip))
