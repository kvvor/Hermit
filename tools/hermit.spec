# PyInstaller specification. Use tools/build_windows.ps1, which also tests the result.
# ruff: noqa: F821 - PyInstaller defines Analysis, PYZ, EXE, COLLECT and SPECPATH.

import os
import re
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
    "pyserial", "python-socks", "zxing-cpp",
):  # fmt: skip
    datas += copy_metadata(distribution)

numbers = tuple(int(number) for number in re.findall(r"\d+", hermit.__version__))
assert len(numbers) == 4, "major, minor, patch and the number of the alpha version"
version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
    kids=[
        StringFileInfo(
            [
                StringTable(
                    "040904B0",
                    [
                        StringStruct("FileDescription", hermit.APP_NAME),
                        StringStruct("ProductName", hermit.APP_NAME),
                        StringStruct("FileVersion", hermit.DISPLAY_VERSION),
                        StringStruct("ProductVersion", hermit.DISPLAY_VERSION),
                        StringStruct("OriginalFilename", "Hermit.exe"),
                    ],
                )
            ]
        ),
        VarFileInfo([VarStruct("Translation", [1033, 1200])]),
    ],
)

analysis = Analysis(
    [str(PACKAGE / "__main__.py")],
    pathex=[str(ROOT / "src")],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "pytest", "PyInstaller", "setuptools", "pip"],
)
executable = EXE(
    PYZ(analysis.pure),
    analysis.scripts,
    exclude_binaries=True,
    name="Hermit",
    icon=str(PACKAGE / "resources" / "brand" / "hermit.ico"),
    version=version_info,
    console=False,
    upx=False,
)
COLLECT(executable, analysis.binaries, analysis.datas, name="Hermit", upx=False)
