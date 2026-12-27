"""``platform`` on Windows gives the same answers without WMI (#177122)."""
import collections
import importlib.util
import platform
import sys
import types

import pytest

import hermes_bootstrap
from hermes_platform.host import facts

WindowsVersion = collections.namedtuple("WindowsVersion", "major minor build platform text")
ARCHITECTURE = {"0": "x86", "9": "AMD64", "12": "ARM64"}


def windows_platform(monkeypatch, *, running, kernel32, native, env, product_type=1):
    """CPython's own ``platform.py`` as a Windows process runs it, with a WMI service that counts its queries."""
    version = type("Version", (WindowsVersion,), {
        "platform_version": kernel32, "product_type": product_type, "service_pack_major": 0, "service_pack_minor": 0,
    })(*running, 2, "")
    registry = types.ModuleType("winreg")
    registry.HKEY_LOCAL_MACHINE = 0
    registry.OpenKeyEx = lambda *a: __import__("contextlib").nullcontext()
    registry.QueryValueEx = lambda key, name: ("Multiprocessor Free", 1)
    queries = []
    service = types.ModuleType("_wmi")

    def exec_query(query):
        queries.append(query)
        if "Win32_Processor" in query:
            return f"Architecture={native}"
        version = ".".join(map(str, max(running, kernel32)))
        return (f"Version={version}\0ProductType={product_type}\0BuildType=Multiprocessor Free"
                "\0ServicePackMajorVersion=0\0ServicePackMinorVersion=0")

    service.exec_query = exec_query
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "getwindowsversion", lambda: version, raising=False)
    monkeypatch.setitem(sys.modules, "winreg", registry)
    monkeypatch.setitem(sys.modules, "_wmi", service)
    monkeypatch.delattr("os.uname", raising=False)
    for name in ("PROCESSOR_ARCHITEW6432", "PROCESSOR_ARCHITECTURE"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    spec = importlib.util.spec_from_file_location("platform", platform.__file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, queries


X64, ARM, X86 = {"PROCESSOR_ARCHITECTURE": "AMD64"}, {"PROCESSOR_ARCHITECTURE": "ARM64"}, {"PROCESSOR_ARCHITECTURE": "x86"}


@pytest.mark.skipif(sys.version_info < (3, 12), reason="platform asks WMI from Python 3.12")
@pytest.mark.parametrize("running, kernel32, product_type", [
    ((10, 0, 19045), (10, 0, 19041), 1), ((10, 0, 22631), (10, 0, 22621), 1), ((10, 0, 26100), (10, 0, 26100), 1),
    ((6, 2, 9200), (10, 0, 26100), 1), ((10, 0, 20348), (10, 0, 20348), 3), ((10, 0, 26100), (10, 0, 26100), 3)])
@pytest.mark.parametrize("native, machine, env", [
    ("9", 0x8664, X64), ("12", 0xAA64, ARM), ("12", 0xAA64, X64), ("9", 0x8664, {**X86, "PROCESSOR_ARCHITEW6432": "AMD64"}),
    ("12", 0xAA64, {**X86, "PROCESSOR_ARCHITEW6432": "ARM64"}), ("0", 0x014C, X86)],
    ids=["x64", "arm64", "x64 Python on arm64", "32-bit Python on x64", "32-bit Python on arm64", "x86"])
def test_platform_gives_the_wmi_answers_without_asking_wmi(monkeypatch, running, kernel32, product_type, native, machine, env):
    def read(module):
        return (module.system(), module.release(), module.version(), module.machine(), module.win32_ver())

    with monkeypatch.context() as patch:
        module, queries = windows_platform(patch, running=running, kernel32=kernel32, native=native, env=env,
                                           product_type=product_type)
        asked = read(module)
        assert queries and asked[3] == ARCHITECTURE[native]
    with monkeypatch.context() as patch:
        module, queries = windows_platform(patch, running=running, kernel32=kernel32, native=native, env=env,
                                           product_type=product_type)
        patch.setitem(sys.modules, "platform", module)
        patch.setattr(hermes_bootstrap, "_IS_WINDOWS", True)
        patch.setattr(facts, "_wow64_native_machine", lambda: machine)
        hermes_bootstrap.answer_platform_without_wmi()
        assert read(module) == asked
        assert queries == []


@pytest.mark.skipif(sys.version_info < (3, 12), reason="platform asks WMI from Python 3.12")
@pytest.mark.platforms("windows")
def test_this_windows_reads_the_same_with_and_without_wmi():
    import _wmi

    def ask(table, *keys):
        rows = _wmi.exec_query(f"SELECT {','.join(keys)} FROM {table}").split("\0")
        return tuple(dict(row.partition("=")[::2] for row in rows)[key] for key in keys)

    os_keys = ("Version", "ProductType", "BuildType", "ServicePackMajorVersion", "ServicePackMinorVersion")
    assert hermes_bootstrap._platform_answer("OS", *os_keys) == ask("Win32_OperatingSystem", *os_keys)
    assert hermes_bootstrap._platform_answer("CPU", "Architecture") == ask("Win32_Processor", "Architecture")
