"""``qtpy6.web.sonde.Blink`` : l'hôte QtWebEngine ne charge aucun pilote Vulkan ([L-108], 10/12/2026). Le fil GPU de
Chromium énumérait les ICD : libGLX_nvidia, chargé puis déchargé, tombait dans son gestionnaire pthread_atfork quand un
autre fil lançait le processus de rendu par fork() (SIGSEGV ≈ 1 s après « DevTools listening », trois rouges web_chromium_*
les 09-10/12/2026, pile sous gdb). L'hôte factice fait la même énumération que Chromium, chargeur en mode bavard."""

import ctypes.util
import glob

import pytest

from qtpy6.web import sonde

HOTE_VULKAN = """
import ctypes, os, signal, sys
vk = ctypes.CDLL("libvulkan.so.1")
n = ctypes.c_uint32()
vk.vkEnumerateInstanceExtensionProperties(None, ctypes.byref(n), None)
sys.stderr.write("DevTools listening on ws://127.0.0.1:1/devtools/browser/x\\n")
sys.stderr.flush()
os.kill(os.getpid(), signal.SIGTRAP)
"""


@pytest.mark.skipif(not ctypes.util.find_library("vulkan") or not glob.glob("/usr/share/vulkan/icd.d/*.json"),
                    reason="ni chargeur Vulkan ni pilote : rien à charger")
def test_hote_ne_charge_aucun_pilote_vulkan(monkeypatch):
    monkeypatch.setattr(sonde, "HOTE", HOTE_VULKAN)
    monkeypatch.setenv("VK_LOADER_DEBUG", "driver")
    with pytest.raises(RuntimeError) as e:
        sonde.Blink("about:blank", 100, 100, gpu=False)
    message = str(e.value)
    trouves = message.count("Found ICD manifest file")
    assert trouves, message
    assert message.count("disabled by env var 'VK_LOADER_DRIVERS_DISABLE'") == trouves, message
    assert "Failed loading library" not in message, message
