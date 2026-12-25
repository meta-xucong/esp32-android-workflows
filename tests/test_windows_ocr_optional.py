"""Offline interface import never requires native WinRT; calls fail closed."""
import builtins
import importlib
from unittest import TestCase
from unittest.mock import patch

class OptionalOCR(TestCase):
    def test_native_interface_can_import_but_never_fabricates_without_winrt(self):
        original=builtins.__import__
        def unavailable(name,*args,**kwargs):
            if name=="winrt" or name.startswith("winrt."):raise ModuleNotFoundError("simulated absent native binding")
            return original(name,*args,**kwargs)
        with patch("builtins.__import__",side_effect=unavailable):
            module=importlib.import_module("phoneflow.device.windows_ocr")
            importlib.reload(module)
            for method,args in ((module.locations,(b"png",(0,0,1,1),1)),(module.pixels,(b"png",1)),(module.recovery_jpeg,(b"png",1)),(module.region_jpeg,(1,1,b"\0"*4,(0,0,1,1),1))):
                with self.subTest(method=method.__name__),self.assertRaises(ModuleNotFoundError):method(*args)
