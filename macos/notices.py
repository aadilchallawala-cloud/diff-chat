"""Collect the notices for the runtime shipped in the Mac download."""
from importlib.metadata import distribution
from pathlib import Path
import shutil
import sys
import sysconfig

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


def write_notices(project, destination):
    destination.mkdir(parents=True)
    shutil.copyfile(project / 'LICENSE', destination / 'diff.txt')
    shutil.copyfile(project / 'static/vendor/LICENSES.txt', destination / 'Web dependencies.txt')
    stdlib = Path(sysconfig.get_path('stdlib'))
    # The python.org macOS installer includes the linked libraries' notices in its RTF.
    mac_license = Path('/Applications/Python 3.13/License.rtf')
    if not mac_license.is_file():
        raise SystemExit('Install the python.org macOS Python 3.13 package to include its binary distribution notices.')
    shutil.copyfile(mac_license, destination / 'Python macOS distribution.rtf')
    shutil.copyfile(stdlib / 'LICENSE.txt', destination / 'Python.txt')

    pending = ['PyInstaller', 'uvicorn', 'fastapi', 'pypdf', 'keyring', 'httpx', 'Pillow']
    visited = set()
    while pending:
        name = canonicalize_name(pending.pop())
        if name in visited:
            continue
        visited.add(name)
        package = distribution(name)
        license_files = []
        for file in package.files or []:
            if file.parts[0].endswith('.dist-info') and (
                    file.name.upper().startswith(('LICENSE', 'COPYING', 'NOTICE'))):
                license_files.append(file)
        if not license_files:
            raise RuntimeError(f'{name} does not provide a license file in its wheel.')
        for file in license_files:
            target = destination / f'{name}-{package.version}' / file.name
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(package.locate_file(file), target)
        # Only the bootloader is shipped from PyInstaller. Its build-time tooling stays outside the app.
        if name != 'pyinstaller':
            for item in package.requires or []:
                requirement = Requirement(item)
                if requirement.marker is None or requirement.marker.evaluate({'extra': ''}):
                    pending.append(requirement.name)


if __name__ == '__main__':
    write_notices(Path(sys.argv[1]), Path(sys.argv[2]))
