# PyInstaller specification. Use tools/build_windows.ps1, which also tests the result.
#
# It makes two programs. Hermit.exe loads everything from the folder app-<version>, so that an update
# can put the next version beside it. HermitUpdater.exe is one single file and needs no other.
# ruff: noqa: F821 - PyInstaller defines Analysis, PYZ, EXE, COLLECT and SPECPATH.

import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)

import hermit

# PyInstaller also looks for libraries in every directory of PATH, and would copy whatever another
# program on this computer has put there. Only Python, its packages and Windows are allowed.
system = Path(os.environ["SystemRoot"])
os.environ["PATH"] = os.pathsep.join([str(system / "System32"), str(system)])

ROOT = Path(SPECPATH).parent
PACKAGE = ROOT / "src" / "hermit"
sys.path.insert(0, str(ROOT / "tools"))
from release import file_version  # noqa: E402

from hermit.updates.package import contents_name  # noqa: E402

datas = collect_data_files("hermit")
hiddenimports = []
for package in ("RNS", "LXMF"):
    # Both packages list the .py files of their own directory to find out what they contain,
    # so the source files must exist next to the compiled modules.
    datas += collect_data_files(package, include_py_files=True)
    hiddenimports += collect_submodules(
        package, filter=lambda name: ".Android" not in name and ".Utilities" not in name
    )
# The metadata directories also contain the licence texts.
for distribution in (
    "rns", "lxmf", "PySide6_Essentials", "shiboken6", "platformdirs", "cryptography", "cffi",
    "pyserial", "python-socks", "zxing-cpp", "tuf", "securesystemslib", "urllib3", "semver", "certifi",
):  # fmt: skip
    datas += copy_metadata(distribution)



def version_info(description: str, file: str) -> VSVersionInfo:
    numbers = file_version(hermit.__version__)
    texts = {
        "FileDescription": description,
        "ProductName": hermit.APP_NAME,
        "FileVersion": hermit.DISPLAY_VERSION,
        "ProductVersion": hermit.DISPLAY_VERSION,
        "OriginalFilename": file,
    }
    table = StringTable("040904B0", [StringStruct(name, text) for name, text in texts.items()])
    return VSVersionInfo(
        ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
        kids=[
            StringFileInfo([table]),
            VarFileInfo([VarStruct("Translation", [1033, 1200])]),
        ],
    )


ICON = str(PACKAGE / "resources" / "brand" / "hermit.ico")
UNUSED = ["tkinter", "pytest", "PyInstaller", "setuptools", "pip"]

analysis = Analysis(
    [str(PACKAGE / "__main__.py")],
    pathex=[str(ROOT / "src")],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=UNUSED,
)
executable = EXE(
    PYZ(analysis.pure),
    analysis.scripts,
    exclude_binaries=True,
    name="Hermit",
    icon=ICON,
    version=version_info(hermit.APP_NAME, "Hermit.exe"),
    console=False,
    upx=False,
    contents_directory=contents_name(hermit.__version__),
)

# The helper verifies and replaces files. It has nothing that could open a connection for Hermit.
helper = Analysis(
    [str(PACKAGE / "updater" / "__main__.py")],
    pathex=[str(ROOT / "src")],
    datas=collect_data_files("hermit", includes=["resources/update/*"]),
    excludes=[*UNUSED, "PySide6", "shiboken6", "RNS", "LXMF", "hermit.ui", "hermit.network"],
)
updater = EXE(
    PYZ(helper.pure),
    helper.scripts,
    helper.binaries,
    helper.datas,
    name="HermitUpdater",
    icon=ICON,
    version=version_info("Hermit Updater", "HermitUpdater.exe"),
    console=False,
    upx=False,
)
COLLECT(executable, updater, analysis.binaries, analysis.datas, name="Hermit", upx=False)
